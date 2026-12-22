"""Tests for AirDeck mobile remote PWA server and embedded Tailscale manager."""

from __future__ import annotations

from typing import Any

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from freefall.remote import build_remote_app
from freefall.tailscale_embed import EmbeddedTailscale


class FakeBridge:
    def __init__(self):
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.mode = "background"
        self.seq = 1

    async def call(self, op: str, **args: Any) -> Any:
        self.calls.append((op, args))
        if op == "observe":
            return {
                "jpeg": "ZmFrZWpwZWc=",
                "seq": self.seq,
                "label": "Listening",
                "mode": self.mode,
                "tasks": [{"id": 1, "title": "check tests", "state": "done", "notes": ["All green"]}],
            }
        if op == "tasks":
            return [{"id": 1, "title": "check tests", "state": "done", "notes": ["All green"]}]
        if op == "run_task":
            return {"id": 2, "title": args["text"], "state": "active"}
        if op == "act":
            return [f"{line} (ok)" for line in args["lines"]]
        if op == "set_mode":
            self.mode = args["mode"]
            return {"mode": self.mode}
        if op == "stop":
            return {"stopped": True}
        raise ValueError(f"unknown op {op}")

    async def close(self) -> None:
        return


def test_remote_requires_auth_and_pairs_with_cookie():
    bridge = FakeBridge()
    app, token = build_remote_app(bridge=bridge, token="test-secret-token-1234567890")
    client = TestClient(app)

    assert client.get("/").status_code == 401
    assert client.get("/api/observe").status_code == 401
    assert client.post("/api/task", json={"text": "hi"}).status_code == 401
    assert client.get("/pair?token=wrong").status_code == 401

    # Manifest and PWA icons are served for Home Screen installation.
    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.json()["name"] == "AirDeck"
    assert client.get("/icon-192.png").status_code == 200
    assert client.get("/icon-512.png").status_code == 200

    # Loopback Mac setup console works and exposes Tailscale status + scannable QR SVG.
    setup = client.get("/setup")
    assert setup.status_code == 200
    assert "AirDeck 手机配对控制台" in setup.text
    qr_resp = client.get("/api/pair-qr.svg")
    assert qr_resp.status_code == 200
    assert qr_resp.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in qr_resp.text and "<path" in qr_resp.text

    from freefall.qr import encode_matrix

    mat = encode_matrix("https://airdeck-mac.tail12345.ts.net/pair?token=AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcd")
    assert len(mat) == len(mat[0]) and len(mat) >= 29
    # Verify top-left 7x7 finder pattern outer ring is dark.
    assert all(mat[0][c] for c in range(7)) and all(mat[6][c] for c in range(7))

    # Valid pairing link sets HttpOnly cookie and redirects to PWA UI.
    pair_res = client.get(f"/pair?token={token}", follow_redirects=False)
    assert pair_res.status_code == 303
    assert pair_res.headers["location"] == "/"

    ui = client.get("/")
    assert ui.status_code == 200
    assert "<title>AirDeck</title>" in ui.text

    obs = client.get("/api/observe")
    assert obs.status_code == 200
    assert obs.json()["seq"] == 1


def test_embedded_tailscale_state_transitions_and_api():
    ts = EmbeddedTailscale(target_url="http://127.0.0.1:8767", hostname="airdeck-mac")
    assert ts.state.status == "off"

    ts.apply_event({"event": "starting", "hostname": "airdeck-mac"})
    assert ts.state.mode == "embedded_tsnet"
    assert ts.state.status == "starting"

    ts.apply_event({"event": "auth_url", "url": "https://login.tailscale.com/a/abc123"})
    assert ts.state.status == "needs_login"
    assert ts.state.auth_url == "https://login.tailscale.com/a/abc123"

    ts.apply_event(
        {
            "event": "ready",
            "ip": "100.64.10.20",
            "dns_name": "airdeck-mac.tailnet.ts.net",
            "https": True,
            "url": "https://airdeck-mac.tailnet.ts.net",
        }
    )
    assert ts.state.status == "ready"
    assert ts.state.https is True
    assert ts.state.url == "https://airdeck-mac.tailnet.ts.net"
    assert ts.state.auth_url == ""

    bridge = FakeBridge()
    app, token = build_remote_app(bridge=bridge, token="test-secret-token-1234567890", tailscale=ts)
    # TestClient without lifespan triggers no subprocess while still reading ts.state.
    client = TestClient(app)
    resp = client.get("/api/tailscale", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ready"
    assert data["url"] == "https://airdeck-mac.tailnet.ts.net"
    assert data["https"] is True


def test_remote_task_act_mode_stop_and_ws():
    bridge = FakeBridge()
    app, token = build_remote_app(bridge=bridge, token="test-secret-token-1234567890", poll_interval_s=0.05)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}

    # Submit editable voice draft to Antigravity with explicit model.
    r = client.post(
        "/api/task",
        json={"text": "打开浏览器搜索 AirDeck", "provider": "antigravity:gemini-4-neon-medium", "mode": "background"},
        headers=headers,
    )
    assert r.status_code == 200
    assert r.json()["id"] == 2
    assert bridge.calls[-1] == (
        "run_task",
        {"text": "打开浏览器搜索 AirDeck", "mode": "background", "provider": "antigravity:gemini-4-neon-medium"},
    )

    # Trackpad click + keyboard shortcut through Freefall safety gate.
    r = client.post("/api/act", json={"lines": ["click 320 180", "press cmd+v"]}, headers=headers)
    assert r.status_code == 200
    assert r.json()["results"] == ["click 320 180 (ok)", "press cmd+v (ok)"]

    # Mode switch + emergency stop.
    assert client.post("/api/mode", json={"mode": "dry-run"}, headers=headers).json() == {"mode": "dry-run"}
    assert client.post("/api/stop", json={}, headers=headers).json() == {"stopped": True}

    # Unauthenticated WS is rejected; authenticated WS receives observe frame.
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws"):
            pass

    with client.websocket_connect(f"/ws?token={token}") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "observe"
        assert msg["data"]["jpeg"] == "ZmFrZWpwZWc="
