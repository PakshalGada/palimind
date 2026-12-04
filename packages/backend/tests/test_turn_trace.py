"""Turn-trace timeline contracts for the v2 chat UI."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from palimind.agent_os.engine.loop import AgentEngine
from palimind.agent_os.engine.providers.fake import ScriptedProvider
from palimind.agent_os.engine.tools import ToolExecutor
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat, traces
from palimind.agent_os.store import schema
from palimind.agents.providers.base import ProviderEvent
from palimind.agents.tools.base import Tool, ToolContext, ToolResult
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    state_store._initialised.clear()
    schema.reset_for_tests()
    chat.reset_for_tests()
    yield
    chat.reset_for_tests()
    schema.reset_for_tests()
    state_store._initialised.clear()


class EchoTool(Tool):
    name = "echo"
    description = "Echo"
    permissions = ("fs-read",)
    timeout_s = 5

    async def run(self, ctx: ToolContext, text: str = "") -> ToolResult:
        return ToolResult(ok=True, output=f"echo:{text}")


def _agent():
    return agent_service.create_agent(
        {
            "name": "trace-agent",
            "display_name": "Trace",
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": ["custom"], "tools": ["echo"]},
        }
    )


def test_timeline_orders_thoughts_and_tools() -> None:
    agent = _agent()
    provider = ScriptedProvider(
        [
            [
                ProviderEvent("thought", {"text": "I should echo."}),
                ProviderEvent("tool_call", {"name": "echo", "arguments": {"text": "hi"}}),
            ],
            [ProviderEvent("message", {"text": "done"})],
        ]
    )
    engine = AgentEngine(
        provider_factory=lambda _pid: provider,
        tool_executor=ToolExecutor(registry={"echo": EchoTool()}),
    )
    result = asyncio.run(chat.send_and_wait(agent.id, "use echo", engine=engine))
    payload = traces.timeline(result["run"])
    assert payload["status"] == "completed"
    assert payload["duration_ms"] >= 0
    kinds = [item["kind"] for item in payload["items"]]
    assert "thought" in kinds
    assert "tool" in kinds
    tool = next(item for item in payload["items"] if item["kind"] == "tool")
    assert tool["tool"] == "echo"
    assert tool["status"] == "ok"
    assert "echo:hi" in tool["output"]


def test_thread_turns_api_returns_timelines(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "api-home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    state_store._initialised.clear()
    schema.reset_for_tests()
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "trace-api",
                "display_name": "Trace API",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        sent = client.post(
            f"/api/v2/agents/{agent['id']}/messages?wait=true",
            json={"text": "hello"},
        )
        assert sent.status_code == 202
        thread_id = sent.json()["thread"]["id"]
        turns = client.get(f"/api/v2/threads/{thread_id}/turns").json()["turns"]
        assert turns
        run_id = turns[0]["run_id"]
        timeline = client.get(f"/api/v2/runs/{run_id}/timeline").json()["timeline"]
        assert timeline["run_id"] == run_id
        assert timeline["status"] == "completed"
