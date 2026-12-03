"""Phase 2 contracts: reviews, approvals, questions and the Control Room."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain.models import (
    ReviewKind,
    ReviewStatus,
    RunStatus,
)
from palimind.agent_os.engine.loop import AgentEngine
from palimind.agent_os.engine.providers.fake import ScriptedProvider
from palimind.agent_os.engine.tools import ToolExecutor
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat
from palimind.agent_os.services import reviews as review_service
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import reviews as review_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import schema as schema_store
from palimind.agent_os.store import threads as thread_store
from palimind.agents.providers.base import ProviderEvent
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
    review_service.reset_for_tests()
    yield
    chat.reset_for_tests()
    review_service.reset_for_tests()
    schema_store.reset_for_tests()
    state_store._initialised.clear()


class ShellTool(Tool):
    name = "shell"
    description = "Run a command"
    permissions = ("shell",)
    timeout_s = 5

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def run(self, ctx: ToolContext, command: str = "") -> ToolResult:
        self.calls.append(command)
        return ToolResult(ok=True, output=f"ran {command}")


def _agent(tools: list[str] | None = None, autonomy: str = "ask"):
    return agent_service.create_agent(
        {
            "name": "alpha",
            "display_name": "Alpha",
            "instructions": "Be brief.",
            "model": {"provider": "fake", "model": "fake-large"},
            "policy": {"autonomy": autonomy},
            "capabilities": {"tool_packs": ["custom"], "tools": tools or []},
        }
    )


async def _until_review(agent_id: str, timeout: float = 2.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        pending = review_store.pending_reviews(agent_id=agent_id)
        if pending:
            return pending[0]
        await asyncio.sleep(0.01)
    raise AssertionError("review was not created")


def test_approval_waits_then_resumes_and_executes() -> None:
    agent = _agent(tools=["shell"])
    tool = ShellTool()
    provider = ScriptedProvider(
        [
            [ProviderEvent("tool_call", {"name": "shell", "arguments": {"command": "echo hi"}})],
            [ProviderEvent("message", {"text": "Done after approval."})],
        ]
    )
    engine = AgentEngine(
        provider_factory=lambda _pid: provider,
        tool_executor=ToolExecutor(registry={"shell": tool}),
    )

    async def scenario() -> tuple[str, Any]:
        result = chat.send_message(agent.id, "run it", wait=True, engine=engine)
        run_id = str(result["run"].id)
        review = await _until_review(agent.id)
        assert review.kind is ReviewKind.APPROVAL
        assert review.evidence["tool"] == "shell"
        assert "Run `echo hi`" in review.title
        await asyncio.to_thread(review_service.approve, review.id, scope="once")
        await result["task"]
        return run_id, review

    run_id, review = asyncio.run(scenario())
    run = run_store.get_run(run_id)
    assert run.status is RunStatus.COMPLETED
    assert run.output == "Done after approval."
    assert tool.calls == ["echo hi"]
    assert review_store.get_review(review.id).status is ReviewStatus.APPROVED
    assert any(item["type"] == ev.RUN_TOOL for item in run.trace)


def test_block_returns_a_denial_without_executing() -> None:
    agent = _agent(tools=["shell"])
    tool = ShellTool()
    provider = ScriptedProvider(
        [
            [ProviderEvent("tool_call", {"name": "shell", "arguments": {"command": "rm -rf x"}})],
            [ProviderEvent("message", {"text": "I did not run it."})],
        ]
    )
    engine = AgentEngine(
        provider_factory=lambda _pid: provider,
        tool_executor=ToolExecutor(registry={"shell": tool}),
    )

    async def scenario() -> str:
        result = chat.send_message(agent.id, "run it", wait=True, engine=engine)
        review = await _until_review(agent.id)
        await asyncio.to_thread(review_service.block, review.id, reason="no")
        await result["task"]
        return str(result["run"].id)

    run_id = asyncio.run(scenario())
    run = run_store.get_run(run_id)
    assert run.status is RunStatus.COMPLETED
    assert tool.calls == []
    assert "Tool 'shell' returned:" in provider.calls[1][-1]["content"]
    assert "blocked" in provider.calls[1][-1]["content"].lower()


def test_scope_agent_persists_an_allow_rule() -> None:
    agent = _agent(tools=["shell"])
    provider = ScriptedProvider(
        [
            [ProviderEvent("tool_call", {"name": "shell", "arguments": {"command": "echo hi"}})],
            [ProviderEvent("message", {"text": "Done."})],
        ]
    )
    engine = AgentEngine(
        provider_factory=lambda _pid: provider,
        tool_executor=ToolExecutor(registry={"shell": ShellTool()}),
    )

    async def scenario() -> None:
        result = chat.send_message(agent.id, "run it", wait=True, engine=engine)
        review = await _until_review(agent.id)
        await asyncio.to_thread(review_service.approve, review.id, scope="agent")
        await result["task"]

    asyncio.run(scenario())
    updated = agent_store.get_agent(agent.id)
    assert any(
        rule.get("action_class") == "exec_local" and rule.get("decision") == "allow"
        for rule in updated.policy.rules
    )


def test_ask_user_creates_a_question_and_returns_the_answer() -> None:
    agent = _agent()
    provider = ScriptedProvider(
        [
            [
                ProviderEvent(
                    "tool_call",
                    {
                        "name": "ask_user",
                        "arguments": {"question": "Which folder?", "options": ["papers", "notes"]},
                    },
                )
            ],
            [ProviderEvent("message", {"text": "Reading papers."})],
        ]
    )
    engine = AgentEngine(provider_factory=lambda _pid: provider)

    async def scenario() -> str:
        result = chat.send_message(agent.id, "start", wait=True, engine=engine)
        review = await _until_review(agent.id)
        assert review.kind is ReviewKind.QUESTION
        assert review.evidence["question"] == "Which folder?"
        await asyncio.to_thread(review_service.answer, review.id, "papers")
        await result["task"]
        return str(result["run"].id)

    run_id = asyncio.run(scenario())
    assert run_store.get_run(run_id).status is RunStatus.COMPLETED
    assert "papers" in provider.calls[1][-1]["content"]


def test_control_room_and_inbox_include_a_pending_approval() -> None:
    agent = _agent(tools=["shell"])
    run = run_store.create_run(agent.id, input="do the thing")
    thread = thread_store.create_thread(agent.id)
    run.thread_id = thread.id
    run_store.update_run(run)
    from palimind.agent_os.engine.tools import evaluate

    decision = evaluate(agent, ShellTool(), {"command": "echo hi"})
    review = review_service.create_approval(
        agent,
        run,
        thread,
        tool="shell",
        arguments={"command": "echo hi"},
        decision=decision,
    )

    from palimind.agent_os.services import control_room

    payload = control_room.control_room()
    assert payload["counts"]["needs_you"] == 1
    assert payload["needs_you"][0]["id"] == review.id
    assert payload["needs_you"][0]["agent_id"] == agent.id
    assert payload["needs_you"][0]["thread_id"] == thread.id
    assert payload["needs_you"][0]["evidence"]["action_class"] == "exec_local"

    review_service.approve(review.id, scope="once")
    assert control_room.inbox()["reviews"] == []


def test_agent_home_reports_outcomes_and_activity() -> None:
    agent = _agent()
    thread = thread_store.create_thread(agent.id)
    run = run_store.create_run(agent.id, thread_id=thread.id, input="Summarize")
    run_store.start_run(run.id)
    run_store.append_trace(run.id, {"type": ev.RUN_TOOL, "tool": "echo", "status": "ok"})
    run_store.finish_run(run.id, status=RunStatus.COMPLETED, output="A short summary")

    payload = agent_service.home(agent.id)
    assert payload["outcomes"][0]["run_id"] == run.id
    assert payload["outcomes"][0]["summary"] == "A short summary"
    assert any(item.get("kind") == ev.RUN_TOOL for item in payload["activity"])
    assert payload["workspace"]["root"]
