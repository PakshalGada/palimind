"""Turn engine contracts: streaming, tools, policy and cancellation."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain.models import RunStatus
from palimind.agent_os.engine.loop import AgentEngine
from palimind.agent_os.engine.providers.fake import ScriptedProvider
from palimind.agent_os.engine.tools import ToolExecutor, evaluate
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import schema as schema_store
from palimind.agents.providers.base import ProviderCapabilities, ProviderEvent
from palimind.agents.tools.base import Tool, ToolContext, ToolResult
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_REVIEW_TIMEOUT", "5")
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    chat.reset_for_tests()
    yield
    chat.reset_for_tests()
    schema_store.reset_for_tests()
    state_store._initialised.clear()


def _agent(provider: str = "fake", *, autonomy: str = "ask", tools: list[str] | None = None):
    payload: dict[str, Any] = {
        "name": "alpha",
        "display_name": "Alpha",
        "instructions": "Be brief.",
        "model": {"provider": provider, "model": "fake-large"},
        "policy": {"autonomy": autonomy},
        "capabilities": {
            "tool_packs": ["custom"] if tools else [],
            "tools": tools or [],
        },
    }
    return agent_service.create_agent(payload)


class EchoTool(Tool):
    name = "echo"
    description = "Echo text"
    permissions = ("fs-read",)
    timeout_s = 5

    async def run(self, ctx: ToolContext, text: str = "") -> ToolResult:
        return ToolResult(ok=True, output=f"echo:{text}")


class SlowProvider:
    id = "slow"
    capabilities = ProviderCapabilities(tools=True, streaming=True)

    def __init__(self) -> None:
        self.interrupted = 0

    async def list_models(self):
        return []

    async def start_session(self, thread_id: str, **_: Any) -> str:
        return thread_id

    async def resume_session(self, thread_id: str, session_id: str, **_: Any) -> str:
        return session_id or thread_id

    async def send_turn(self, *args: Any, **kwargs: Any) -> AsyncIterator[ProviderEvent]:
        yield ProviderEvent("turn_started", {})
        await asyncio.sleep(30)
        yield ProviderEvent("message", {"text": "late"})

    async def interrupt(self, session_id: str) -> None:
        self.interrupted += 1

    async def read_usage(self, session_id: str) -> dict[str, Any]:
        return {}

    async def close(self) -> None:
        return None


def test_plain_turn_persists_message_and_events() -> None:
    agent = _agent()
    provider = ScriptedProvider([[ProviderEvent("message", {"text": "hello there"})]])
    seen: list[tuple[str, dict[str, Any]]] = []

    async def emit(event_type: str, data: dict[str, Any]) -> None:
        seen.append((event_type, data))

    engine = AgentEngine(provider_factory=lambda _pid: provider, emit=emit)
    result = asyncio.run(chat.send_and_wait(agent.id, "hi", engine=engine))

    assert result["run"].status is RunStatus.COMPLETED
    assert result["run"].output == "hello there"
    assert [message.role for message in result["messages"]] == ["user", "assistant"]
    types = [item[0] for item in seen]
    assert ev.RUN_STARTED in types
    assert ev.MESSAGE_DELTA in types
    assert ev.MESSAGE_CREATED in types
    assert ev.RUN_COMPLETED in types
    assert provider.calls[0][0]["role"] == "system"
    assert "Alpha" in provider.calls[0][0]["content"]


def test_tool_call_executes_and_returns_to_model() -> None:
    agent = _agent(tools=["echo"])
    provider = ScriptedProvider(
        [
            [ProviderEvent("tool_call", {"name": "echo", "arguments": {"text": "hi"}})],
            [ProviderEvent("message", {"text": "done"})],
        ]
    )
    engine = AgentEngine(
        provider_factory=lambda _pid: provider,
        tool_executor=ToolExecutor(registry={"echo": EchoTool()}),
    )
    result = asyncio.run(chat.send_and_wait(agent.id, "use echo", engine=engine))

    assert result["run"].status is RunStatus.COMPLETED
    assert result["run"].output == "done"
    assert any(item["type"] == ev.RUN_TOOL for item in result["run"].trace)
    assert len(provider.calls) == 2
    assert provider.calls[1][-1]["content"].startswith("Tool 'echo' returned:")


def test_risky_tool_waits_for_approval_and_can_be_blocked() -> None:
    class ShellTool(Tool):
        name = "shell"
        description = "Run a command"
        permissions = ("shell",)
        timeout_s = 5

        async def run(self, ctx: ToolContext, command: str = "") -> ToolResult:
            return ToolResult(ok=True, output="ran")

    agent = _agent(tools=["shell"])
    decision = evaluate(agent, ShellTool(), {"command": "echo hi"})
    assert decision.decision.value == "ask"
    assert not decision.allowed
    hard = evaluate(agent, ShellTool(), {"command": "rm -rf /"})
    assert hard.decision.value == "block"
    assert hard.hard_block

    provider = ScriptedProvider(
        [
            [ProviderEvent("tool_call", {"name": "shell", "arguments": {"command": "ls"}})],
            [ProviderEvent("message", {"text": "I need permission first."})],
        ]
    )
    engine = AgentEngine(
        provider_factory=lambda _pid: provider,
        tool_executor=ToolExecutor(registry={"shell": ShellTool()}),
    )
    from palimind.agent_os.services import reviews as review_service
    from palimind.agent_os.store import reviews as review_store

    async def scenario():
        result = chat.send_message(agent.id, "run ls", wait=True, engine=engine)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 2
        review = None
        while loop.time() < deadline:
            pending = review_store.pending_reviews(agent_id=agent.id)
            if pending:
                review = pending[0]
                break
            await asyncio.sleep(0.01)
        assert review is not None
        review_service.block(review.id, reason="not allowed")
        await result["task"]
        return result["run"].id

    run_id = asyncio.run(scenario())
    run = run_store.get_run(run_id)
    assert run.status is RunStatus.COMPLETED
    tool_events = [item for item in run.trace if item["type"] == ev.RUN_TOOL]
    assert tool_events and tool_events[0]["status"] == "error"
    assert provider.calls[1][-1]["content"].startswith("Tool 'shell' returned:")
    assert "blocked" in provider.calls[1][-1]["content"].lower()


def test_autonomy_act_allows_a_risky_tool() -> None:
    class ShellTool(Tool):
        name = "shell"
        description = "Run a command"
        permissions = ("shell",)
        timeout_s = 5

        async def run(self, ctx: ToolContext, command: str = "") -> ToolResult:
            return ToolResult(ok=True, output="ran")

    agent = _agent(tools=["shell"], autonomy="act")
    assert evaluate(agent, ShellTool(), {"command": "ls"}).allowed

    provider = ScriptedProvider(
        [
            [ProviderEvent("tool_call", {"name": "shell", "arguments": {"command": "ls"}})],
            [ProviderEvent("message", {"text": "ran it"})],
        ]
    )
    engine = AgentEngine(
        provider_factory=lambda _pid: provider,
        tool_executor=ToolExecutor(registry={"shell": ShellTool()}),
    )
    result = asyncio.run(chat.send_and_wait(agent.id, "run ls", engine=engine))
    tool_events = [item for item in result["run"].trace if item["type"] == ev.RUN_TOOL]
    assert tool_events and tool_events[0]["status"] == "ok"


def test_stop_cancels_an_in_flight_run() -> None:
    agent = agent_store.create_agent(
        agent_service.agent_from_payload(
            {"name": "slow", "model": {"provider": "slow", "model": "slow"}}
        )
    )
    provider = SlowProvider()
    engine = AgentEngine(provider_factory=lambda _pid: provider)

    async def scenario() -> RunStatus:
        result = chat.send_message(agent.id, "wait", wait=True, engine=engine)
        run_id = str(result["run"].id)
        for _ in range(200):
            current = run_store.get_run(run_id)
            if current is not None and current.status is RunStatus.RUNNING:
                break
            await asyncio.sleep(0.01)
        chat.stop_run(run_id)
        run = await chat.wait_for_run(run_id, timeout=10)
        return run.status

    assert asyncio.run(scenario()) is RunStatus.CANCELLED
