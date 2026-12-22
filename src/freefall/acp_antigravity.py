"""Thin interactive ACP client for the user's own Antigravity CLI (`agy acp`).

How this stays within Google Antigravity's consumer `oauth-personal` boundary:

- Freefall never reads, copies, or forwards Google OAuth tokens or credential
  files. It launches the user's trusted `agy` binary (`agy acp`) with a trimmed
  environment, letting `agy` manage its own sign-in and session state.
- Antigravity remains the agent: Freefall does NOT inject an outer system
  prompt, serialized tool schemas, or replayed conversation history into
  `session/prompt`. Every turn sends only the user's raw utterance.
- Desktop observation and safety-gated actions are exposed to `agy acp` as a
  standard ACP MCP server (`freefall mcp`) in `session/new`, so every click,
  keystroke, and confirmation still passes through Freefall's own safety gate
  and mode (Dry-run, Background, Drive, Guide).
- Model selection (e.g. `antigravity:gemini-4-hydrogen-medium` or
  `antigravity:default`) uses standard ACP `session/set_model`.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from . import __version__
from .providers import chatgpt
from .providers.base import ProviderError

VENDOR_ALIASES = frozenset({"antigravity", "agy"})
DEFAULT_MODEL = "default"
RECOMMENDED_MODELS: tuple[str, ...] = (
    "default",
    "gemini-4-hydrogen-medium",
    "gemini-helium-medium",
    "gemini-4-neon-medium",
    "gemini-4-carbon-medium",
    "gemini-3.8-flash-medium",
)

# Freefall's own MCP tools already pass through Freefall's safety gate and
# interactive confirmation flow, so the ACP permission handshake for them can
# allow-once without double-prompting. Any non-Freefall tool (shell, file edit,
# etc.) is declined unless a permission callback explicitly approves it.
FREEFALL_MCP_TOOLS = frozenset(
    {
        "freefall_observe",
        "freefall_act",
        "freefall_point",
        "freefall_stop",
        "freefall_set_mode",
        "freefall_tasks",
        "freefall_task_status",
        "freefall_decide",
    }
)

SIGN_IN_HINT = "Run `agy` in Terminal and sign in with your Google Account (Google AI Ultra / Pro / personal)."
INSTALL_HINT = (
    "Freefall could not find a trusted Antigravity CLI (`agy`). Install it from "
    "antigravity.google/docs/getting-started, sign in, or set FREEFALL_AGY_BIN to its absolute path."
)


def is_antigravity_spec(spec: str | None) -> bool:
    """True when a provider spec selects the Antigravity ACP route."""
    if not spec:
        return False
    vendor = spec.split(":", 1)[0].strip().lower()
    return vendor in VENDOR_ALIASES


def parse_antigravity_model(spec: str | None) -> str:
    """Extract the requested model slug from `antigravity:<model>` ("" = default)."""
    if not spec or ":" not in spec:
        return ""
    model = spec.split(":", 1)[1].strip()
    return "" if model in ("", DEFAULT_MODEL) else model


def find_agy(config: Any = None, env: dict[str, str] | None = None, home: Path | None = None) -> str | None:
    """Absolute path to a trusted `agy` binary, or None. Looks only; never installs."""
    if chatgpt.ownership_issue():
        return None
    env = os.environ if env is None else env
    explicit = getattr(config, "agy_bin", "") if config is not None else ""
    explicit = explicit or env.get("FREEFALL_AGY_BIN", "")
    if explicit.strip():
        expanded = os.path.expanduser(explicit.strip())
        return chatgpt.trusted_executable(expanded)
    base_home = home or Path.home()
    seen: set[str] = set()
    for folder in [*chatgpt._candidate_dirs(base_home), *chatgpt._path_dirs(env)]:
        if folder in seen or not chatgpt._safe_owner(Path(folder)):
            continue
        seen.add(folder)
        found = chatgpt.trusted_executable(os.path.join(folder, "agy"))
        if found:
            return found
    return None


def agy_env(agy_bin: str, env: dict[str, str] | None = None, home: Path | None = None) -> dict[str, str]:
    """Trimmed environment for `agy acp`: no third-party API keys, trusted PATH only."""
    return chatgpt.child_env(agy_bin, os.environ if env is None else env, home)


def mcp_server_spec(port: int = 8765, python_bin: str | None = None) -> dict[str, Any]:
    """Standard ACP stdio MCP server descriptor pointing back to this Freefall brain."""
    exe = python_bin or sys.executable
    return {
        "name": "freefall",
        "command": exe,
        "args": ["-m", "freefall", "mcp"],
        "env": [{"name": "FREEFALL_PORT", "value": str(port)}],
    }


def _extract_text_delta(update: dict[str, Any]) -> str:
    """Pull streamed assistant text from an ACP `session/update` payload."""
    kind = str(update.get("sessionUpdate") or update.get("type") or "")
    if kind not in ("agent_message_chunk", "agent_message", "text_delta"):
        return ""
    content = update.get("content")
    if isinstance(content, dict):
        if content.get("type") == "text" and isinstance(content.get("text"), str):
            return content["text"]
    elif isinstance(content, list):
        parts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        return "".join(parts)
    if isinstance(update.get("text"), str):
        return update["text"]
    return ""


def _tool_name_from_permission(params: dict[str, Any]) -> str:
    """Best-effort extraction of the tool name from ACP `session/request_permission`."""
    tool_call = params.get("toolCall") or params.get("tool_call") or {}
    candidates = [
        tool_call.get("title"),
        tool_call.get("name"),
        tool_call.get("toolName"),
        (tool_call.get("rawInput") or {}).get("name") if isinstance(tool_call.get("rawInput"), dict) else None,
        params.get("toolName"),
        params.get("title"),
    ]
    for c in candidates:
        if isinstance(c, str) and c.strip():
            raw = c.strip()
            # MCP tools are often named `freefall__freefall_observe`, `mcp_freefall_freefall_act`, or `freefall_act`.
            for name in FREEFALL_MCP_TOOLS:
                if raw == name or raw.endswith(f"_{name}") or raw.endswith(f"/{name}") or raw.endswith(f":{name}"):
                    return name
            return raw
    return ""


def _pick_allow_option(options: Any) -> str | None:
    """Select an `allow_once` (or `allow`) optionId from ACP permission options."""
    if not isinstance(options, list):
        return None
    for preferred in ("allow_once", "allow", "allow_always"):
        for opt in options:
            if not isinstance(opt, dict):
                continue
            kind = str(opt.get("kind") or "").lower()
            opt_id = opt.get("optionId") or opt.get("id")
            if kind == preferred and isinstance(opt_id, str) and opt_id:
                return opt_id
    return None


@dataclass
class ACPTurnResult:
    text: str = ""
    stop_reason: str = "end_turn"
    tools_called: list[str] = field(default_factory=list)


class ACPTransport:
    """Line-delimited JSON-RPC transport over `agy acp` stdio."""

    def __init__(self, argv: list[str], cwd: str | None = None, env: dict[str, str] | None = None):
        self.argv = list(argv)
        self.cwd = cwd
        self.env = env
        self.proc: asyncio.subprocess.Process | None = None
        self._stderr: deque[str] = deque(maxlen=40)
        self._stderr_task: asyncio.Task | None = None
        self._write_lock = asyncio.Lock()

    async def start(self) -> None:
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *self.argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.cwd,
                env=self.env,
                limit=16 << 20,
            )
        except OSError as exc:
            raise ProviderError(f"Could not start Antigravity CLI ({self.argv[0]}): {exc}") from exc
        self._stderr_task = asyncio.create_task(self._drain_stderr())

    async def _drain_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        try:
            while True:
                line = await self.proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").strip()
                if text:
                    self._stderr.append(text[:300])
        except asyncio.CancelledError:
            pass

    def stderr_tail(self) -> str:
        return " | ".join(list(self._stderr)[-5:])

    async def send(self, payload: dict[str, Any]) -> None:
        if self.proc is None or self.proc.stdin is None or self.proc.returncode is not None:
            raise ProviderError("Antigravity CLI (`agy acp`) is not running")
        raw = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        async with self._write_lock:
            try:
                self.proc.stdin.write(raw)
                await self.proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                raise ProviderError(f"Antigravity CLI connection closed: {exc}") from exc

    async def recv(self) -> dict[str, Any] | None:
        if self.proc is None or self.proc.stdout is None:
            return None
        while True:
            line = await self.proc.stdout.readline()
            if not line:
                return None
            text = line.decode("utf-8", "replace").strip()
            if not text:
                continue
            try:
                msg = json.loads(text)
            except ValueError:
                continue
            if isinstance(msg, dict):
                return msg

    async def close(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is not None:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            if proc.returncode is None:
                try:
                    async with asyncio.timeout(2.0):
                        await proc.wait()
                except TimeoutError:
                    try:
                        proc.terminate()
                        async with asyncio.timeout(2.0):
                            await proc.wait()
                    except (TimeoutError, ProcessLookupError):
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
        if self._stderr_task is not None:
            self._stderr_task.cancel()
            try:
                await self._stderr_task
            except asyncio.CancelledError:
                pass
            self._stderr_task = None


class AntigravityACPClient:
    """Thin interactive ACP client driving one `agy acp` session with Freefall MCP."""

    def __init__(
        self,
        *,
        agy_bin: str | None = None,
        model: str = "",
        workdir: str | None = None,
        port: int = 8765,
        transport: Any = None,
        python_bin: str | None = None,
        turn_timeout_s: float = 180.0,
        permission_handler: Callable[[dict[str, Any]], Awaitable[bool]] | None = None,
    ):
        self.agy_bin = agy_bin
        self.model = "" if model in ("", DEFAULT_MODEL) else model
        self.workdir = workdir or str(Path.home() / ".freefall" / "antigravity-workdir")
        self.port = port
        self.python_bin = python_bin
        self.turn_timeout_s = turn_timeout_s
        self.permission_handler = permission_handler

        self._t = transport
        self._reader: asyncio.Task | None = None
        self._next_id = 0
        self._pending: dict[int, asyncio.Future] = {}
        self._updates: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.session_id: str | None = None
        self.active_model: str = self.model
        self.closed = False
        self._started = False
        self._lock = asyncio.Lock()

    async def ensure_started(self, model: str | None = None) -> None:
        """Start `agy acp`, initialize ACP, open a session with `freefall mcp`, and select model."""
        desired_model = self.model if model is None else ("" if model in ("", DEFAULT_MODEL) else model)
        async with self._lock:
            if self._started and not self.closed and self.session_id:
                if desired_model and desired_model != self.active_model:
                    await self._set_model(desired_model)
                return

            if self._t is None:
                exe = self.agy_bin or find_agy()
                if not exe:
                    raise ProviderError(chatgpt.ownership_issue() or INSTALL_HINT)
                Path(self.workdir).mkdir(mode=0o700, parents=True, exist_ok=True)
                self._t = ACPTransport([exe, "acp"], cwd=self.workdir, env=agy_env(exe))
            if hasattr(self._t, "start"):
                await self._t.start()
            self.closed = False
            self._reader = asyncio.create_task(self._read_loop())

            try:
                await self.request(
                    "initialize",
                    {
                        "protocolVersion": 1,
                        "clientInfo": {"name": "freefall", "version": __version__},
                        "clientCapabilities": {},
                    },
                    timeout=30.0,
                )
                created = await self.request(
                    "session/new",
                    {
                        "cwd": self.workdir,
                        "mcpServers": [mcp_server_spec(self.port, python_bin=self.python_bin)],
                    },
                    timeout=30.0,
                )
                sid = str((created or {}).get("sessionId") or "")
                if not sid:
                    raise ProviderError(f"Antigravity ACP session/new returned no sessionId. {SIGN_IN_HINT}")
                self.session_id = sid
                if desired_model:
                    await self._set_model(desired_model)
                self._started = True
            except BaseException:
                await self.close()
                raise

    async def _set_model(self, model: str) -> None:
        if not self.session_id or not model:
            return
        try:
            await self.request(
                "session/set_model",
                {"sessionId": self.session_id, "modelId": model},
                timeout=15.0,
            )
            self.active_model = model
        except ProviderError as exc:
            # Some ACP builds expose model selection via session/set_config_option.
            if "method not found" in str(exc).lower() or "-32601" in str(exc):
                await self.request(
                    "session/set_config_option",
                    {"sessionId": self.session_id, "configId": "model", "value": model},
                    timeout=15.0,
                )
                self.active_model = model
            else:
                raise

    async def _read_loop(self) -> None:
        try:
            while True:
                msg = await self._t.recv()
                if msg is None:
                    break
                if "method" in msg and "id" in msg:
                    asyncio.create_task(self._handle_server_request(msg))
                elif "id" in msg and msg["id"] in self._pending:
                    fut = self._pending.pop(msg["id"])
                    if not fut.done():
                        fut.set_result(msg)
                elif msg.get("method") == "session/update":
                    self._updates.put_nowait(msg.get("params") or {})
        except asyncio.CancelledError:
            pass
        finally:
            self.closed = True
            tail = self._t.stderr_tail() if hasattr(self._t, "stderr_tail") else ""
            err = ProviderError("Antigravity CLI (`agy acp`) stopped" + (f": {tail}" if tail else ""))
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(err)
            self._pending.clear()
            self._updates.put_nowait(None)

    async def _handle_server_request(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "session/request_permission":
            tool_name = _tool_name_from_permission(params)
            allow_id = _pick_allow_option(params.get("options"))
            allowed = False
            if tool_name in FREEFALL_MCP_TOOLS:
                allowed = True
            elif self.permission_handler is not None:
                try:
                    allowed = bool(await self.permission_handler(params))
                except Exception:
                    allowed = False
            if allowed and allow_id:
                outcome = {"outcome": "selected", "optionId": allow_id}
            else:
                outcome = {"outcome": "cancelled"}
            await self.reply(msg, result={"outcome": outcome})
            return
        await self.reply(msg, error={"code": -32601, "message": f"unsupported ACP client method: {method}"})

    async def request(self, method: str, params: dict[str, Any], timeout: float = 60.0) -> Any:
        if self.closed:
            raise ProviderError("Antigravity CLI (`agy acp`) is not running")
        self._next_id += 1
        rid = self._next_id
        fut = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        await self._t.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        try:
            async with asyncio.timeout(timeout):
                msg = await fut
        except TimeoutError as exc:
            self._pending.pop(rid, None)
            raise ProviderError(f"Antigravity ACP {method} timed out after {timeout:.0f}s") from exc
        if "error" in msg:
            err = msg["error"]
            detail = err.get("message") if isinstance(err, dict) else str(err)
            code = err.get("code") if isinstance(err, dict) else None
            prefix = f"Antigravity ACP {method} failed"
            if code is not None:
                prefix += f" ({code})"
            hint = f" {SIGN_IN_HINT}" if "auth" in str(detail).lower() or "login" in str(detail).lower() else ""
            raise ProviderError(f"{prefix}: {detail}{hint}")
        return msg.get("result")

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        if self.closed:
            return
        await self._t.send({"jsonrpc": "2.0", "method": method, "params": params})

    async def reply(self, req: dict[str, Any], result: Any = None, error: dict[str, Any] | None = None) -> None:
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": req["id"]}
        if error is not None:
            body["error"] = error
        else:
            body["result"] = result
        try:
            await self._t.send(body)
        except ProviderError:
            pass

    async def prompt(
        self,
        text: str,
        *,
        model: str | None = None,
        on_delta: Callable[[str], Awaitable[None]] | None = None,
        on_tool: Callable[[str, str], Awaitable[None]] | None = None,
    ) -> ACPTurnResult:
        """Send ONLY the user's raw prompt to `agy acp` and stream updates until completion."""
        raw_text = text.strip()
        if not raw_text:
            raise ValueError("empty prompt")
        await self.ensure_started(model=model)
        assert self.session_id is not None

        # Drain any stale notifications from an earlier cancelled turn.
        while not self._updates.empty():
            try:
                self._updates.get_nowait()
            except asyncio.QueueEmpty:
                break

        chunks: list[str] = []
        tools_called: list[str] = []
        prompt_task = asyncio.create_task(
            self.request(
                "session/prompt",
                {
                    "sessionId": self.session_id,
                    "prompt": [{"type": "text", "text": raw_text}],
                },
                timeout=self.turn_timeout_s,
            )
        )

        async def consume_updates() -> None:
            while True:
                upd = await self._updates.get()
                if upd is None:
                    break
                if upd.get("sessionId") and upd.get("sessionId") != self.session_id:
                    continue
                inner = upd.get("update") if isinstance(upd.get("update"), dict) else upd
                delta = _extract_text_delta(inner)
                if delta:
                    chunks.append(delta)
                    if on_delta is not None:
                        await on_delta(delta)
                kind = str(inner.get("sessionUpdate") or inner.get("type") or "")
                if kind in ("tool_call", "tool_call_update"):
                    title = str(inner.get("title") or inner.get("toolCallId") or "tool")
                    status = str(inner.get("status") or kind)
                    if title not in tools_called:
                        tools_called.append(title)
                    if on_tool is not None:
                        await on_tool(title, status)

        consumer = asyncio.create_task(consume_updates())
        try:
            res = await prompt_task
            # Yield briefly so final queued session/update chunks flush before stopping consumer.
            await asyncio.sleep(0)
            while not self._updates.empty():
                upd = self._updates.get_nowait()
                if upd is None:
                    break
                inner = upd.get("update") if isinstance(upd.get("update"), dict) else upd
                delta = _extract_text_delta(inner)
                if delta:
                    chunks.append(delta)
                    if on_delta is not None:
                        await on_delta(delta)
            stop_reason = str((res or {}).get("stopReason") or "end_turn")
            return ACPTurnResult(text="".join(chunks).strip(), stop_reason=stop_reason, tools_called=tools_called)
        except asyncio.CancelledError:
            prompt_task.cancel()
            await self.cancel()
            raise
        finally:
            consumer.cancel()
            try:
                await consumer
            except asyncio.CancelledError:
                pass
            if not prompt_task.done():
                prompt_task.cancel()
                try:
                    await prompt_task
                except BaseException:
                    pass

    async def cancel(self) -> None:
        """Ask `agy acp` to cancel the active turn immediately."""
        if self.session_id and not self.closed:
            try:
                await self.notify("session/cancel", {"sessionId": self.session_id})
            except ProviderError:
                pass

    async def close(self) -> None:
        self.closed = True
        self._started = False
        self.session_id = None
        if self._reader is not None:
            self._reader.cancel()
            try:
                await self._reader
            except asyncio.CancelledError:
                pass
            self._reader = None
        if self._t is not None and hasattr(self._t, "close"):
            await self._t.close()
