"""Embedded Tailscale (`tsnet`) sidecar manager and system Tailscale detector for AirDeck.

AirDeck prefers its bundled Go `airdeck-tsnet` binary (built from `tsnet-bridge/`),
which embeds an official Tailscale node with automatic MagicDNS HTTPS (`ListenTLS`)
and WebSocket reverse proxying directly inside AirDeck — no standalone Tailscale
desktop app required on the Mac.

If the `airdeck-tsnet` binary has not been built yet, AirDeck gracefully checks for
an existing system `tailscale` CLI (`tailscale status --json`) so users with
Tailscale already installed still get an instant `100.x.y.z` / MagicDNS URL.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable


@dataclass
class TailscaleState:
    mode: str = "off"  # "embedded_tsnet" | "system_cli" | "off"
    status: str = "off"  # "off" | "starting" | "needs_login" | "ready" | "error"
    hostname: str = "airdeck-mac"
    ip: str = ""
    dns_name: str = ""
    https: bool = False
    url: str = ""
    auth_url: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def find_tsnet_binary(explicit: str | None = None) -> str | None:
    """Locate the compiled `airdeck-tsnet` Go sidecar binary."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    env_bin = os.environ.get("AIRDECK_TSNET_BIN", "").strip()
    if env_bin:
        candidates.append(Path(env_bin).expanduser())
    here = Path(__file__).resolve()
    repo_root = here.parents[2]
    candidates.extend(
        [
            here.parent / "bin" / "airdeck-tsnet",
            repo_root / "tsnet-bridge" / "airdeck-tsnet",
            Path.home() / ".airdeck" / "bin" / "airdeck-tsnet",
            Path("/Applications/AirDeck.app/Contents/MacOS/airdeck-tsnet"),
        ]
    )
    for p in candidates:
        try:
            if p.is_file() and os.access(p, os.X_OK):
                return str(p)
        except OSError:
            continue
    which = shutil.which("airdeck-tsnet")
    return which


def detect_system_tailscale(port: int = 8767) -> TailscaleState | None:
    """Detect a running system Tailscale daemon via `tailscale status --json`."""
    exe = shutil.which("tailscale") or (
        "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
        if Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale").is_file()
        else None
    )
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [exe, "status", "--json"],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        if proc.returncode != 0:
            return None
        data = json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    if data.get("BackendState") != "Running":
        return None
    self_info = data.get("Self") or {}
    ips = self_info.get("TailscaleIPs") or []
    ipv4 = next((ip for ip in ips if isinstance(ip, str) and "." in ip), ips[0] if ips else "")
    dns_name = str(self_info.get("DNSName") or "").rstrip(".")
    host = dns_name or ipv4
    if not host:
        return None
    return TailscaleState(
        mode="system_cli",
        status="ready",
        hostname=str(self_info.get("HostName") or "mac"),
        ip=ipv4,
        dns_name=dns_name,
        https=False,
        url=f"http://{host}:{port}",
    )


class EmbeddedTailscale:
    """Manages one `airdeck-tsnet` subprocess and streams its JSONL lifecycle events."""

    def __init__(
        self,
        *,
        target_url: str,
        hostname: str = "airdeck-mac",
        state_dir: str | None = None,
        auth_key: str | None = None,
        use_tls: bool = True,
        binary: str | None = None,
        on_change: Callable[[TailscaleState], None] | None = None,
    ):
        self.target_url = target_url
        self.hostname = hostname
        self.state_dir = state_dir or str(Path.home() / ".airdeck" / "tsnet")
        self.auth_key = auth_key or os.environ.get("TS_AUTHKEY", "")
        self.use_tls = use_tls
        self.binary = binary
        self.on_change = on_change
        self.state = TailscaleState(hostname=hostname)
        self._proc: asyncio.subprocess.Process | None = None
        self._reader_task: asyncio.Task | None = None

    def _notify(self) -> None:
        if self.on_change is not None:
            try:
                self.on_change(self.state)
            except Exception:
                pass

    def build_argv(self, binary_path: str) -> list[str]:
        argv = [
            binary_path,
            "-hostname",
            self.hostname,
            "-state-dir",
            self.state_dir,
            "-target",
            self.target_url,
            f"-tls={'true' if self.use_tls else 'false'}",
        ]
        return argv

    def apply_event(self, payload: dict[str, Any]) -> None:
        """Apply one JSONL event from `airdeck-tsnet` to `self.state`."""
        kind = str(payload.get("event") or "")
        if kind == "starting":
            self.state.mode = "embedded_tsnet"
            self.state.status = "starting"
            self.state.hostname = str(payload.get("hostname") or self.hostname)
            self.state.error = ""
        elif kind == "auth_url":
            self.state.mode = "embedded_tsnet"
            self.state.status = "needs_login"
            self.state.auth_url = str(payload.get("url") or "")
        elif kind == "ready":
            self.state.mode = "embedded_tsnet"
            self.state.status = "ready"
            self.state.ip = str(payload.get("ip") or "")
            self.state.dns_name = str(payload.get("dns_name") or "")
            self.state.https = bool(payload.get("https"))
            self.state.url = str(payload.get("url") or "")
            self.state.auth_url = ""
            self.state.error = ""
        elif kind == "error":
            self.state.status = "error"
            self.state.error = str(payload.get("message") or "unknown tsnet error")
        self._notify()

    async def start(self) -> TailscaleState:
        exe = find_tsnet_binary(self.binary)
        if not exe:
            # Fall back to detecting an existing system Tailscale installation.
            port = 8767
            try:
                port = int(self.target_url.rsplit(":", 1)[-1].split("/", 1)[0])
            except ValueError:
                pass
            sys_state = detect_system_tailscale(port=port)
            if sys_state is not None:
                self.state = sys_state
                self._notify()
                return self.state
            self.state = TailscaleState(
                mode="off",
                status="error",
                hostname=self.hostname,
                error="airdeck-tsnet binary not found (run scripts/build_airdeck_mac.sh or `cd tsnet-bridge && go build -o airdeck-tsnet .`)",
            )
            self._notify()
            return self.state

        env = dict(os.environ)
        if self.auth_key:
            env["TS_AUTHKEY"] = self.auth_key

        self.state = TailscaleState(mode="embedded_tsnet", status="starting", hostname=self.hostname)
        self._notify()
        self._proc = await asyncio.create_subprocess_exec(
            *self.build_argv(exe),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        self._reader_task = asyncio.create_task(self._read_events())
        return self.state

    async def _read_events(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        try:
            while True:
                line = await self._proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").strip()
                if not text:
                    continue
                try:
                    payload = json.loads(text)
                except ValueError:
                    continue
                if isinstance(payload, dict):
                    self.apply_event(payload)
        except asyncio.CancelledError:
            pass

    async def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.returncode is None:
            try:
                proc.terminate()
                async with asyncio.timeout(3.0):
                    await proc.wait()
            except (TimeoutError, ProcessLookupError):
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
        if self._reader_task is not None:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
            self._reader_task = None
