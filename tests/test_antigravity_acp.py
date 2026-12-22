"""Tests for the compliant Antigravity Thin ACP client and Session routing."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from freefall.acp_antigravity import (
    AntigravityACPClient,
    is_antigravity_spec,
    parse_antigravity_model,
)
from freefall.cli import _key_vendor
from freefall.config import Config
from freefall.safety import egress
from freefall.server.session import Session


class FakeACPTransport:
    """In-memory mock of `agy acp` stdio JSON-RPC server."""

    def __init__(self, *, fallback_config_option: bool = False, request_shell_permission: bool = False):
        self.sent: list[dict[str, Any]] = []
        self._incoming: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.fallback_config_option = fallback_config_option
        self.request_shell_permission = request_shell_permission
        self.permission_replies: list[dict[str, Any]] = []
        self.closed = False

    async def start(self) -> None:
        return

    async def send(self, payload: dict[str, Any]) -> None:
        self.sent.append(payload)
        method = payload.get("method")
        rid = payload.get("id")
        if method is None and rid is not None:
            # Reply to a server-initiated request (session/request_permission).
            self.permission_replies.append(payload)
            return
        if method == "initialize":
            self._incoming.put_nowait({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1}})
        elif method == "session/new":
            self._incoming.put_nowait({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": "acp_sess_1"}})
        elif method == "session/set_model":
            if self.fallback_config_option:
                self._incoming.put_nowait(
                    {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"}}
                )
            else:
                self._incoming.put_nowait({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "session/set_config_option":
            self._incoming.put_nowait({"jsonrpc": "2.0", "id": rid, "result": {}})
        elif method == "session/prompt":
            # Emit tool permission requests to verify Freefall MCP auto-allow vs shell deny.
            self._incoming.put_nowait(
                {
                    "jsonrpc": "2.0",
                    "id": 9001,
                    "method": "session/request_permission",
                    "params": {
                        "sessionId": "acp_sess_1",
                        "toolCall": {"title": "mcp_freefall_freefall_observe"},
                        "options": [{"optionId": "allow-1", "kind": "allow_once"}],
                    },
                }
            )
            if self.request_shell_permission:
                self._incoming.put_nowait(
                    {
                        "jsonrpc": "2.0",
                        "id": 9002,
                        "method": "session/request_permission",
                        "params": {
                            "sessionId": "acp_sess_1",
                            "toolCall": {"title": "run_command"},
                            "options": [{"optionId": "allow-shell", "kind": "allow_once"}],
                        },
                    }
                )
            # Emit tool update + streaming text deltas + final prompt response.
            self._incoming.put_nowait(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": "acp_sess_1",
                        "update": {"sessionUpdate": "tool_call", "title": "freefall_observe", "status": "in_progress"},
                    },
                }
            )
            self._incoming.put_nowait(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": "acp_sess_1",
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": "Opened "},
                        },
                    },
                }
            )
            self._incoming.put_nowait(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": "acp_sess_1",
                        "update": {
                            "sessionUpdate": "agent_message_chunk",
                            "content": {"type": "text", "text": "Safari."},
                        },
                    },
                }
            )
            self._incoming.put_nowait({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})

    async def recv(self) -> dict[str, Any] | None:
        return await self._incoming.get()

    async def close(self) -> None:
        self.closed = True
        self._incoming.put_nowait(None)


def test_spec_parsing_and_no_api_key_required():
    assert is_antigravity_spec("antigravity:gemini-4-hydrogen-medium")
    assert is_antigravity_spec("agy:default")
    assert not is_antigravity_spec("gemini:gemini-3.1-flash-lite")

    assert parse_antigravity_model("antigravity:gemini-4-hydrogen-medium") == "gemini-4-hydrogen-medium"
    assert parse_antigravity_model("antigravity:default") == ""
    assert parse_antigravity_model("agy:") == ""

    assert _key_vendor("antigravity:gemini-4-neon-medium") is None
    assert _key_vendor("agy:default") is None


def test_egress_allows_switching_antigravity_models():
    cfg = Config(provider="antigravity:gemini-4-hydrogen-medium")
    assert egress.check("provider", "antigravity:gemini-4-neon-medium", cfg) == "antigravity:gemini-4-neon-medium"
    assert egress.check("provider", "agy:default", cfg) == "agy:default"
    with pytest.raises(ValueError):
        egress.check("provider", "openai:gpt-6-luna", cfg)


def test_acp_client_handshake_model_selection_mcp_and_permissions():
    async def scenario():
        transport = FakeACPTransport(request_shell_permission=True)
        client = AntigravityACPClient(
            model="gemini-4-hydrogen-medium",
            port=8799,
            transport=transport,
            python_bin="/usr/bin/python3",
        )
        deltas: list[str] = []
        tools: list[tuple[str, str]] = []

        async def on_delta(d: str):
            deltas.append(d)

        async def on_tool(name: str, status: str):
            tools.append((name, status))

        res = await client.prompt("open Safari", on_delta=on_delta, on_tool=on_tool)
        # Allow permission handler tasks to flush replies.
        await asyncio.sleep(0.02)
        await client.close()

        assert res.text == "Opened Safari."
        assert res.stop_reason == "end_turn"
        assert "".join(deltas) == "Opened Safari."
        assert ("freefall_observe", "in_progress") in tools

        methods = [m.get("method") for m in transport.sent if "method" in m]
        assert methods[:4] == ["initialize", "session/new", "session/set_model", "session/prompt"]

        # Verify standard ACP MCP server registration points to `freefall mcp`.
        new_params = transport.sent[1]["params"]
        assert new_params["mcpServers"][0]["name"] == "freefall"
        assert new_params["mcpServers"][0]["args"] == ["-m", "freefall", "mcp"]
        assert new_params["mcpServers"][0]["env"] == [{"name": "FREEFALL_PORT", "value": "8799"}]

        # Verify model selection was explicitly requested.
        assert transport.sent[2]["params"] == {"sessionId": "acp_sess_1", "modelId": "gemini-4-hydrogen-medium"}

        # Verify §6 Thin Client compliance: prompt contains ONLY raw user text.
        prompt_params = transport.sent[3]["params"]
        assert prompt_params == {"sessionId": "acp_sess_1", "prompt": [{"type": "text", "text": "open Safari"}]}

        # Verify Freefall MCP tool was auto-allowed, while arbitrary shell tool was cancelled.
        by_id = {r["id"]: r["result"]["outcome"] for r in transport.permission_replies}
        assert by_id[9001] == {"outcome": "selected", "optionId": "allow-1"}
        assert by_id[9002] == {"outcome": "cancelled"}

    asyncio.run(scenario())


def test_acp_client_model_fallback_to_set_config_option():
    async def scenario():
        transport = FakeACPTransport(fallback_config_option=True)
        client = AntigravityACPClient(model="gemini-helium-medium", transport=transport)
        res = await client.prompt("check status")
        await client.close()
        assert res.text == "Opened Safari."
        methods = [m.get("method") for m in transport.sent if "method" in m]
        assert "session/set_model" in methods
        assert "session/set_config_option" in methods

    asyncio.run(scenario())


def test_session_routes_antigravity_without_api_key_and_allows_nested_act():
    async def scenario():
        cfg = Config(provider="antigravity:gemini-4-hydrogen-medium", decider="local")
        session = Session(cfg)
        emitted: list[tuple[str, dict[str, Any]]] = []

        async def fake_emit(kind, **data):
            emitted.append((kind, data))

        session.emit = fake_emit  # type: ignore[method-assign]
        transport = FakeACPTransport()
        session.acp = AntigravityACPClient(model="gemini-4-hydrogen-medium", transport=transport)

        # Even while acp_active is True, a nested `act` call from `freefall mcp` must NOT raise idle().
        task_info = await session.start("check my browser tab", mode="dry-run")
        assert task_info["title"] == "check my browser tab"
        assert session.job is not None
        await session.job

        say_events = [d["text"] for k, d in emitted if k == "say"]
        assert say_events == ["Opened Safari."]
        await session.close()

    asyncio.run(scenario())
