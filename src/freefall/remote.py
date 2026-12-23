"""AirDeck Mobile Remote PWA server with built-in Tailscale (`tsnet`) support.

Implemented cleanly on top of Freefall's local brain control socket (`mcp.Bridge`)
and Starlette:

- Serves the installable AirDeck mobile PWA (`/`, `/manifest.webmanifest`, PNG icons)
  with live Mac screen WebSocket streaming, editable voice drafts -> Antigravity ACP,
  virtual trackpad, virtual keyboard / Mac shortcuts, and emergency stop.
- Optionally embeds the `airdeck-tsnet` Go sidecar (`--tailscale`) so AirDeck gets
  its own WireGuard Tailscale node + automatic MagicDNS HTTPS (`https://airdeck-mac.*.ts.net`)
  without requiring the standalone Tailscale desktop app.
- Exposes a loopback-only Mac pairing dashboard at `http://127.0.0.1:<port>/setup`
  showing live Tailscale login / HTTPS status and one-tap pairing links.
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import os
import secrets
import socket
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from . import qr
from .mcp import Bridge
from .tailscale_embed import EmbeddedTailscale, TailscaleState, detect_system_tailscale

COOKIE_NAME = "freefall_remote_session"
UI_PATH = Path(__file__).with_name("remote_ui.html")
ASSETS_DIR = Path(__file__).with_name("assets")


def _is_real_lan_ip(ip: str) -> bool:
    """True for private RFC1918 LAN IPs (skipping loopback, Tailscale/CGNAT 100.64/10, Fake-IP 198.18/15)."""
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    if addr.is_loopback or addr.is_link_local or addr.is_multicast:
        return False
    if addr in ipaddress.IPv4Network("100.64.0.0/10"):
        return False
    if addr in ipaddress.IPv4Network("198.18.0.0/15"):
        return False
    return addr.is_private


def _detect_lan_ip() -> str:
    """Best-effort real Wi-Fi/Ethernet LAN IP (avoids virtual TUN/Tailscale 100.x adapters)."""
    # On macOS, ask ipconfig for active Wi-Fi/Ethernet interfaces first so VPN/TUN routes don't mask en0.
    for iface in ("en0", "en1", "en2"):
        try:
            out = subprocess.check_output(
                ["ipconfig", "getifaddr", iface],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=1.0,
            ).strip()
            if out and _is_real_lan_ip(out):
                return out
        except Exception:
            pass
    for probe in ("192.168.1.1", "10.0.0.1", "8.8.8.8"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((probe, 80))
                ip = s.getsockname()[0]
                if ip and _is_real_lan_ip(ip):
                    return ip
        except OSError:
            pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


def _is_loopback_client(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1", "localhost", "testclient")


def _token_ok(presented: str | None, expected: str) -> bool:
    if not isinstance(presented, str) or not presented:
        return False
    return hmac.compare_digest(presented.encode("utf-8"), expected.encode("utf-8"))


def _authorized_http(request: Request, token: str) -> bool:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        if _token_ok(auth[7:].strip(), token):
            return True
    cookie = request.cookies.get(COOKIE_NAME)
    return _token_ok(cookie, token)


def _authorized_ws(ws: WebSocket, token: str) -> bool:
    auth = ws.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        if _token_ok(auth[7:].strip(), token):
            return True
    if _token_ok(ws.cookies.get(COOKIE_NAME), token):
        return True
    return _token_ok(ws.query_params.get("token"), token)


def _setup_dashboard_html(port: int, lan_ip: str, token: str) -> str:
    lan_pair = f"http://{lan_ip}:{port}/pair?token={token}"
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>AirDeck · Mac 手机配对控制台</title>
  <style>
    body {{ margin:0; background:#0b0e14; color:#f1f5f9; font-family:-apple-system,BlinkMacSystemFont,"SF Pro Display","PingFang SC",sans-serif; display:flex; min-height:100vh; align-items:center; justify-content:center; padding:24px; }}
    .card {{ width:100%; max-width:560px; background:rgba(22,27,38,0.92); border:1px solid rgba(255,255,255,0.1); border-radius:20px; padding:26px; box-shadow:0 24px 60px rgba(0,0,0,0.45); }}
    .head {{ display:flex; align-items:center; gap:14px; margin-bottom:18px; }}
    .head img {{ width:56px; height:56px; border-radius:14px; }}
    h1 {{ margin:0; font-size:22px; }}
    .sub {{ color:#94a3b8; font-size:13px; margin-top:3px; }}
    .box {{ background:#0f1420; border:1px solid rgba(255,255,255,0.08); border-radius:14px; padding:14px; margin-top:14px; }}
    .label {{ font-size:12px; color:#94a3b8; margin-bottom:6px; display:flex; justify-content:space-between; align-items:center; gap:8px; }}
    .badge {{ padding:2px 8px; border-radius:999px; font-size:11px; font-weight:600; background:rgba(56,189,248,0.2); color:#7dd3fc; }}
    .badge.ok {{ background:rgba(34,197,94,0.2); color:#86efac; }}
    .badge.warn {{ background:rgba(245,158,11,0.2); color:#fde68a; }}
    code {{ display:block; word-break:break-all; font-size:12px; color:#e2e8f0; background:#070a10; padding:10px; border-radius:10px; }}
    .row {{ display:flex; gap:10px; margin-top:10px; }}
    a.btn, button {{ flex:1; text-align:center; text-decoration:none; border:none; border-radius:10px; padding:10px 14px; font-weight:600; font-size:13px; cursor:pointer; background:linear-gradient(135deg,#38bdf8,#6366f1); color:#fff; }}
    button.sec {{ background:rgba(255,255,255,0.08); color:#e2e8f0; }}
    button.sec.active {{ background:rgba(56,189,248,0.25); color:#e0f2fe; outline:1px solid rgba(56,189,248,0.6); }}
  </style>
</head>
<body>
  <div class="card">
    <div class="head">
      <img src="/icon-192.png" alt="AirDeck" />
      <div>
        <h1>AirDeck 手机配对控制台</h1>
        <div class="sub">同 Wi-Fi 超低延迟直连 · 内置 Tailscale 远程穿透 · Antigravity (Ultra)</div>
      </div>
    </div>

    <div class="box">
      <div class="label"><span>内置 Tailscale 节点状态</span><span id="tsBadge" class="badge">检查中…</span></div>
      <div id="tsDesc" style="font-size:13px;color:#cbd5e1;margin-bottom:8px;">正在读取状态…</div>
      <div id="authRow" class="row" style="display:none;">
        <a id="authLink" class="btn" target="_blank" rel="noopener">打开 Tailscale 授权登录</a>
      </div>
    </div>

    <div class="box">
      <div class="label">
        <span>手机扫码配对</span>
        <span style="font-size:11px;color:#7dd3fc;">在家选 Wi-Fi 更快，出门选 Tailscale</span>
      </div>
      <div class="row" style="margin-top:0;margin-bottom:10px;">
        <button id="modeLanBtn" class="sec active">🏠 同 Wi-Fi 直连（超低延迟）</button>
        <button id="modeTsBtn" class="sec">🌐 Tailscale 远程</button>
      </div>
      <div style="display:flex;justify-content:center;padding:12px;background:#fff;border-radius:14px;margin:8px auto 12px;width:216px;height:216px;">
        <img id="qrImg" src="/api/pair-qr.svg?mode=lan" alt="AirDeck Pairing QR" style="width:192px;height:192px;display:block;" />
      </div>
      <code id="pairUrl">{lan_pair}</code>
      <div class="row">
        <button id="copyBtn">复制配对链接</button>
        <button id="openLocalBtn" class="sec">本机预览 AirDeck</button>
      </div>
    </div>
  </div>
  <script>
    const token = {json.dumps(token)};
    const lanPair = {json.dumps(lan_pair)};
    const tsBadge = document.getElementById("tsBadge");
    const tsDesc = document.getElementById("tsDesc");
    const authRow = document.getElementById("authRow");
    const authLink = document.getElementById("authLink");
    const pairUrlEl = document.getElementById("pairUrl");
    const qrImg = document.getElementById("qrImg");
    const modeLanBtn = document.getElementById("modeLanBtn");
    const modeTsBtn = document.getElementById("modeTsBtn");
    let qrMode = "lan";
    let tsPair = "";
    let lastShown = "";

    function renderQR() {{
      const useTs = qrMode === "ts" && !!tsPair;
      const u = useTs ? tsPair : lanPair;
      modeLanBtn.classList.toggle("active", !useTs);
      modeTsBtn.classList.toggle("active", useTs);
      pairUrlEl.textContent = u;
      if (u !== lastShown) {{
        lastShown = u;
        qrImg.src = `/api/pair-qr.svg?mode=${{useTs ? "ts" : "lan"}}&t=${{Date.now()}}`;
      }}
    }}

    modeLanBtn.onclick = () => {{ qrMode = "lan"; renderQR(); }};
    modeTsBtn.onclick = () => {{ qrMode = "ts"; renderQR(); }};

    async function refresh() {{
      try {{
        const res = await fetch("/api/tailscale");
        const st = await res.json();
        if (st.status === "ready" && st.url) {{
          tsBadge.className = "badge ok";
          tsBadge.textContent = st.https ? "Tailscale HTTPS 已就绪" : "Tailscale 已连接";
          tsDesc.textContent = `节点 ${{st.hostname}} · IP ${{st.ip || "-"}} · ${{st.dns_name || st.url}}`;
          authRow.style.display = "none";
          tsPair = `${{st.url}}/pair?token=${{token}}`;
        }} else if (st.status === "needs_login" && st.auth_url) {{
          tsBadge.className = "badge warn";
          tsBadge.textContent = "等待登录 Tailscale";
          tsDesc.textContent = "首次启动内置 Tailscale 节点，点击下方按钮登录一次即可永久绑定。";
          authLink.href = st.auth_url;
          authRow.style.display = "flex";
          tsPair = "";
        }} else if (st.status === "starting") {{
          tsBadge.className = "badge";
          tsBadge.textContent = "启动中…";
          tsDesc.textContent = `正在初始化内置 Tailscale 节点 (${{st.hostname}})…`;
          authRow.style.display = "none";
        }} else if (st.status === "error") {{
          tsBadge.className = "badge warn";
          tsBadge.textContent = "未启用 / 回退局域网";
          tsDesc.textContent = st.error || "请检查 airdeck-tsnet 二进制";
          authRow.style.display = "none";
          tsPair = "";
        }} else {{
          tsBadge.className = "badge";
          tsBadge.textContent = "局域网模式";
          tsDesc.textContent = "启动时加上 --tailscale 可自动启用内置 Tailscale 远程 HTTPS。";
          authRow.style.display = "none";
          tsPair = "";
        }}
        renderQR();
      }} catch (_) {{}}
    }}
    document.getElementById("copyBtn").onclick = async () => {{
      await navigator.clipboard.writeText(pairUrlEl.textContent);
      document.getElementById("copyBtn").textContent = "已复制 ✓";
      setTimeout(() => document.getElementById("copyBtn").textContent = "复制配对链接", 1600);
    }};
    document.getElementById("openLocalBtn").onclick = () => {{
      location.href = `/pair?token=${{encodeURIComponent(token)}}`;
    }};
    refresh();
    setInterval(refresh, 2000);
  </script>
</body>
</html>"""


def build_remote_app(
    *,
    bridge: Bridge | None = None,
    token: str | None = None,
    poll_interval_s: float | None = None,
    tailscale: EmbeddedTailscale | None = None,
    port: int = 8767,
) -> tuple[Starlette, str]:
    """Build the AirDeck Starlette mobile PWA app and return `(app, token)`."""
    bridge = bridge or Bridge()
    secret = (token or os.environ.get("FREEFALL_REMOTE_TOKEN") or "").strip() or secrets.token_urlsafe(32)
    if poll_interval_s is None:
        raw_ms = os.environ.get("AIRDECK_POLL_MS", "").strip()
        try:
            poll_interval_s = max(0.05, min(2.0, float(raw_ms) / 1000.0)) if raw_ms else 0.15
        except ValueError:
            poll_interval_s = 0.15
    html_text = UI_PATH.read_text(encoding="utf-8")
    lan_ip = _detect_lan_ip()
    fallback_ts = detect_system_tailscale(port=port) if tailscale is None else None
    wake_event = asyncio.Event()

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        if tailscale is not None:
            await tailscale.start()
        try:
            yield
        finally:
            if tailscale is not None:
                await tailscale.stop()

    def current_ts_state() -> TailscaleState:
        if tailscale is not None:
            return tailscale.state
        if fallback_ts is not None:
            return fallback_ts
        return TailscaleState()

    async def manifest(_request: Request):
        return JSONResponse(
            {
                "name": "AirDeck",
                "short_name": "AirDeck",
                "description": "Control your Mac & Antigravity AI from your phone over Tailscale",
                "start_url": "/",
                "display": "standalone",
                "background_color": "#0b0e14",
                "theme_color": "#0b0e14",
                "icons": [
                    {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
                    {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
                ],
            },
            media_type="application/manifest+json",
        )

    async def icon_192(_request: Request):
        return FileResponse(ASSETS_DIR / "airdeck-icon-192.png", media_type="image/png")

    async def icon_512(_request: Request):
        return FileResponse(ASSETS_DIR / "airdeck-icon-512.png", media_type="image/png")

    async def setup_page(request: Request):
        if not _is_loopback_client(request):
            return JSONResponse({"error": "setup console is loopback-only"}, status_code=403)
        return HTMLResponse(_setup_dashboard_html(port, lan_ip, secret))

    async def api_tailscale(request: Request):
        if not (_is_loopback_client(request) or _authorized_http(request, secret)):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return JSONResponse(current_ts_state().to_dict())

    async def api_pair_qr(request: Request):
        if not _is_loopback_client(request):
            return JSONResponse({"error": "pairing QR is loopback-only"}, status_code=403)
        mode = (request.query_params.get("mode") or "").strip().lower()
        st = current_ts_state()
        if mode == "lan":
            base = f"http://{lan_ip}:{port}"
        elif mode == "ts" and st.status == "ready" and st.url:
            base = st.url
        else:
            base = st.url if (st.status == "ready" and st.url) else f"http://{lan_ip}:{port}"
        svg = qr.render_svg(f"{base}/pair?token={secret}")
        return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})

    async def pair(request: Request):
        given = request.query_params.get("token", "")
        if not _token_ok(given, secret):
            return JSONResponse({"error": "invalid pairing token"}, status_code=401)
        resp = RedirectResponse(url="/", status_code=303)
        is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
        resp.set_cookie(
            COOKIE_NAME,
            secret,
            httponly=True,
            secure=is_https,
            samesite="strict",
            max_age=7 * 24 * 3600,
        )
        return resp

    async def index(request: Request):
        if not _authorized_http(request, secret):
            return HTMLResponse(
                "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<body style='background:#0b0e14;color:#f1f5f9;font-family:sans-serif;padding:32px;text-align:center;'>"
                "<h3>AirDeck 未配对</h3><p style='color:#94a3b8'>请使用 Mac 端打印的 <code>/pair?token=...</code> 配对链接访问。</p></body>",
                status_code=401,
            )
        return HTMLResponse(html_text)

    async def api_observe(request: Request):
        if not _authorized_http(request, secret):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            data = await bridge.call("observe")
            return JSONResponse(data)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def api_tasks(request: Request):
        if not _authorized_http(request, secret):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            return JSONResponse({"tasks": await bridge.call("tasks")})
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def api_task(request: Request):
        if not _authorized_http(request, secret):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            body = await request.json()
            text = str(body.get("text") or "").strip()
            if not text:
                return JSONResponse({"error": "empty text"}, status_code=400)
            kwargs: dict[str, Any] = {"text": text}
            if body.get("mode"):
                kwargs["mode"] = str(body["mode"])
            if body.get("provider"):
                kwargs["provider"] = str(body["provider"])
            res = await bridge.call("run_task", **kwargs)
            wake_event.set()
            return JSONResponse(res)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def api_act(request: Request):
        if not _authorized_http(request, secret):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            body = await request.json()
            lines = body.get("lines")
            if not isinstance(lines, list) or not lines or not all(isinstance(x, str) for x in lines):
                return JSONResponse({"error": "lines must be a non-empty list of strings"}, status_code=400)
            res = await bridge.call("act", lines=lines)
            wake_event.set()
            return JSONResponse({"results": res})
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def api_mode(request: Request):
        if not _authorized_http(request, secret):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            body = await request.json()
            mode = str(body.get("mode") or "")
            res = await bridge.call("set_mode", mode=mode)
            wake_event.set()
            return JSONResponse(res)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def api_stop(request: Request):
        if not _authorized_http(request, secret):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            res = await bridge.call("stop")
            wake_event.set()
            return JSONResponse(res)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def ws_stream(ws: WebSocket):
        if not _authorized_ws(ws, secret):
            await ws.close(code=4401, reason="unauthorized")
            return
        await ws.accept()
        last_seq: int | None = None
        last_state: str | None = None
        try:
            while True:
                try:
                    obs = await bridge.call("observe")
                    seq = obs.get("seq")
                    state_sig = json.dumps(
                        [obs.get("label"), obs.get("mode"), obs.get("tasks")],
                        sort_keys=True,
                    )
                    if seq != last_seq or state_sig != last_state:
                        payload = dict(obs)
                        if seq == last_seq:
                            payload.pop("jpeg", None)
                        await ws.send_json({"type": "observe", "data": payload})
                        last_seq = seq
                        last_state = state_sig
                except Exception as exc:
                    await ws.send_json({"type": "error", "message": str(exc)})
                wake_event.clear()
                try:
                    await asyncio.wait_for(wake_event.wait(), timeout=poll_interval_s)
                except asyncio.TimeoutError:
                    pass
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass

    app = Starlette(
        lifespan=lifespan,
        routes=[
            Route("/manifest.webmanifest", manifest, methods=["GET"]),
            Route("/icon-192.png", icon_192, methods=["GET"]),
            Route("/icon-512.png", icon_512, methods=["GET"]),
            Route("/setup", setup_page, methods=["GET"]),
            Route("/pair", pair, methods=["GET"]),
            Route("/", index, methods=["GET"]),
            Route("/api/tailscale", api_tailscale, methods=["GET"]),
            Route("/api/pair-qr.svg", api_pair_qr, methods=["GET"]),
            Route("/api/observe", api_observe, methods=["GET"]),
            Route("/api/tasks", api_tasks, methods=["GET"]),
            Route("/api/task", api_task, methods=["POST"]),
            Route("/api/act", api_act, methods=["POST"]),
            Route("/api/mode", api_mode, methods=["POST"]),
            Route("/api/stop", api_stop, methods=["POST"]),
            WebSocketRoute("/ws", ws_stream),
        ],
    )
    return app, secret


def run_remote(
    host: str = "127.0.0.1",
    port: int = 8767,
    token: str | None = None,
    *,
    tailscale_enabled: bool = False,
    ts_hostname: str = "airdeck-mac",
    ts_auth_key: str | None = None,
    ts_tls: bool = True,
) -> None:
    """Start the AirDeck mobile remote PWA server (with optional embedded Tailscale tsnet)."""
    import uvicorn

    secret = (token or os.environ.get("FREEFALL_REMOTE_TOKEN") or "").strip() or secrets.token_urlsafe(32)
    ts_mgr: EmbeddedTailscale | None = None

    def on_ts_change(st: TailscaleState) -> None:
        if st.status == "needs_login" and st.auth_url:
            print(f"\n[Tailscale] 首次登录请打开: {st.auth_url}\n", flush=True)
        elif st.status == "ready" and st.url:
            print(f"\n[Tailscale] 已就绪 ({'HTTPS' if st.https else 'HTTP'}) -> {st.url}/pair?token={secret}\n", flush=True)
        elif st.status == "error" and st.error:
            print(f"\n[Tailscale] 提示: {st.error}\n", flush=True)

    if tailscale_enabled:
        ts_mgr = EmbeddedTailscale(
            target_url=f"http://127.0.0.1:{port}",
            hostname=ts_hostname,
            auth_key=ts_auth_key,
            use_tls=ts_tls,
            on_change=on_ts_change,
        )

    app, secret = build_remote_app(token=secret, tailscale=ts_mgr, port=port)
    display_host = _detect_lan_ip() if host in ("0.0.0.0", "::") else host
    pair_url = f"http://{display_host}:{port}/pair?token={secret}"
    print("\nAirDeck Mobile Remote (Built-in Tailscale + Antigravity)")
    print(f"  Mac Setup : http://127.0.0.1:{port}/setup")
    print(f"  LAN Pair  : {pair_url}")
    if tailscale_enabled:
        print(f"  Tailscale : starting embedded node `{ts_hostname}` (HTTPS={'on' if ts_tls else 'off'})...")
    elif host == "127.0.0.1":
        print("  Tip       : add `--tailscale` for anywhere HTTPS access, or `--lan` for local Wi-Fi.")
    print("  Security  : keep pairing URLs private; every desktop action runs through Freefall's safety gate.\n", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning")
