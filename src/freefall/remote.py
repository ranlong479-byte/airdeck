"""Mobile remote control web/PWA server (`freefall remote`).

Inspired by Sharkode's phone-to-desktop control workflow, implemented cleanly
on top of Freefall's local brain control socket (`mcp.Bridge`) and Starlette:

- Streams live screen observations (`observe`) to a phone browser over WebSocket.
- Accepts Sharkode-style editable voice drafts / AI prompts -> `run_task`
  (works seamlessly with `antigravity:<model>` via `agy acp` + `freefall mcp`).
- Routes virtual trackpad / tap-to-click / virtual keyboard inputs through
  Freefall's `act` safety gate and mode (`background`, `dry-run`, `drive`, `guide`).
- Protects every API and WebSocket endpoint with a 256-bit per-run token
  (cookie set by `/pair?token=...` or `Authorization: Bearer <token>`).
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import secrets
import socket
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from .mcp import Bridge

COOKIE_NAME = "freefall_remote_session"
UI_PATH = Path(__file__).with_name("remote_ui.html")


def _detect_lan_ip() -> str:
    """Best-effort local LAN/Tailscale IP for printing the phone pairing URL."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("100.100.100.100", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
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


def build_remote_app(
    *,
    bridge: Bridge | None = None,
    token: str | None = None,
    poll_interval_s: float = 0.5,
) -> tuple[Starlette, str]:
    """Build the Starlette mobile remote app and return `(app, token)`."""
    bridge = bridge or Bridge()
    secret = (token or os.environ.get("FREEFALL_REMOTE_TOKEN") or "").strip() or secrets.token_urlsafe(32)
    html_text = UI_PATH.read_text(encoding="utf-8")

    async def pair(request: Request):
        given = request.query_params.get("token", "")
        if not _token_ok(given, secret):
            return JSONResponse({"error": "invalid pairing token"}, status_code=401)
        resp = RedirectResponse(url="/", status_code=303)
        resp.set_cookie(
            COOKIE_NAME,
            secret,
            httponly=True,
            samesite="strict",
            max_age=7 * 24 * 3600,
        )
        return resp

    async def index(request: Request):
        if not _authorized_http(request, secret):
            return HTMLResponse(
                "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<body style='background:#0b0e14;color:#f1f5f9;font-family:sans-serif;padding:32px;text-align:center;'>"
                "<h3>Freefall Remote 未配对</h3><p style='color:#94a3b8'>请使用终端打印的 <code>/pair?token=...</code> 配对链接访问。</p></body>",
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
            return JSONResponse(res)
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def api_stop(request: Request):
        if not _authorized_http(request, secret):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        try:
            res = await bridge.call("stop")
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
                            payload.pop("jpeg", None)  # avoid resending identical JPEG bytes
                        await ws.send_json({"type": "observe", "data": payload})
                        last_seq = seq
                        last_state = state_sig
                except Exception as exc:
                    await ws.send_json({"type": "error", "message": str(exc)})
                await asyncio.sleep(poll_interval_s)
        except (WebSocketDisconnect, asyncio.CancelledError):
            pass

    app = Starlette(
        routes=[
            Route("/pair", pair, methods=["GET"]),
            Route("/", index, methods=["GET"]),
            Route("/api/observe", api_observe, methods=["GET"]),
            Route("/api/tasks", api_tasks, methods=["GET"]),
            Route("/api/task", api_task, methods=["POST"]),
            Route("/api/act", api_act, methods=["POST"]),
            Route("/api/mode", api_mode, methods=["POST"]),
            Route("/api/stop", api_stop, methods=["POST"]),
            WebSocketRoute("/ws", ws_stream),
        ]
    )
    return app, secret


def run_remote(host: str = "127.0.0.1", port: int = 8767, token: str | None = None) -> None:
    """Start the mobile remote PWA server and print the phone pairing URL."""
    import uvicorn

    app, secret = build_remote_app(token=token)
    display_host = _detect_lan_ip() if host in ("0.0.0.0", "::") else host
    pair_url = f"http://{display_host}:{port}/pair?token={secret}"
    print("\nFreefall Mobile Remote (Sharkode-style PWA)")
    print(f"  Listening : http://{host}:{port}")
    print(f"  Pair URL  : {pair_url}")
    if host == "127.0.0.1":
        print("  Tip       : pass --lan (or --host 0.0.0.0) to connect from your phone over Wi-Fi / Tailscale.")
    print("  Security  : keep the pair URL private; every control action still passes through Freefall's safety gate.\n")
    uvicorn.run(app, host=host, port=port, log_level="warning")
