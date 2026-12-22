"""Tests for the Sharkode-inspired mobile remote PWA server (`freefall remote`)."""

from __future__ import annotations

from typing import Any

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from freefall.remote import build_remote_app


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

    # Valid pairing link sets HttpOnly cookie and redirects to PWA UI.
    pair_res = client.get(f"/pair?token={token}", follow_redirects=False)
    assert pair_res.status_code == 303
    assert pair_res.headers["location"] == "/"

    ui = client.get("/")
    assert ui.status_code == 200
    assert "Freefall Remote" in ui.text

    obs = client.get("/api/observe")
    assert obs.status_code == 200
    assert obs.json()["seq"] == 1


def test_remote_task_act_mode_stop_and_ws():
    bridge = FakeBridge()
    app, token = build_remote_app(bridge=bridge, token="test-secret-token-1234567890", poll_interval_s=0.05)
    client = TestClient(app)
    headers = {"Authorization": f"Bearer {token}"}

    # Submit editable voice draft to Antigravity with explicit model.
    r = client.post(
        "/api/task",
        json={"text": "打开浏览器搜索 Freefall", "provider": "antigravity:gemini-4-neon-medium", "mode": "background"},
        headers=headers,
    )
    assert r.status_code == 200
    assert r.json()["id"] == 2
    assert bridge.calls[-1] == (
        "run_task",
        {"text": "打开浏览器搜索 Freefall", "mode": "background", "provider": "antigravity:gemini-4-neon-medium"},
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
