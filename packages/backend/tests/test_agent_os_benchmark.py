"""Deterministic Agent OS v2 benchmark scenarios.

Run with:

    cd packages/backend && python -m pytest tests/test_agent_os_benchmark.py -q

Every scenario uses the scripted provider, a temporary state database and no
network.  Optional live runs belong in a separate integration job.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from palimind.agent_os.domain.models import PolicyDecision
from palimind.agent_os.domain.policy import evaluate_action
from palimind.agent_os.engine.loop import AgentEngine
from palimind.agent_os.engine.providers.fake import ScriptedProvider
from palimind.agent_os.engine.tools import ToolExecutor
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat, run_manager
from palimind.agent_os.services import desk as desk_service
from palimind.agent_os.services import groups as group_service
from palimind.agent_os.services import policy as policy_service
from palimind.agent_os.services import reviews as review_service
from palimind.agent_os.services import teach as teach_service
from palimind.agent_os.services import triggers as trigger_service
from palimind.agent_os.services import work as work_service
from palimind.agent_os.store import reviews as review_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import schema as schema_store
from palimind.agent_os.store import triggers as trigger_store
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
    trigger_service.reset_for_tests()
    yield
    chat.reset_for_tests()
    review_service.reset_for_tests()
    trigger_service.reset_for_tests()
    schema_store.reset_for_tests()
    state_store._initialised.clear()


def _agent(name: str, tools: list[str] | None = None):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "instructions": "Be brief.",
            "model": {"provider": "fake", "model": "fake"},
            "capabilities": {"tool_packs": ["custom"], "tools": tools or []},
        }
    )


def _engine(text: str = "Benchmark result.") -> AgentEngine:
    provider = ScriptedProvider([[ProviderEvent("message", {"text": text})]])
    return AgentEngine(provider_factory=lambda _pid: provider)


async def _wait_for_review(agent_id: str):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 3
    while loop.time() < deadline:
        pending = review_store.pending_reviews(agent_id=agent_id)
        if pending:
            return pending[0]
        await asyncio.sleep(0.01)
    raise AssertionError("review not created")


def test_benchmark_standing_goal() -> None:
    agent = _agent("standing")
    goal = work_service.create_goal(
        agent.id,
        {"title": "Weekly brief", "cadence": "cron", "schedule": "0 9 * * 1"},
    )
    trigger = trigger_store.require_trigger(goal["trigger_id"])
    due = trigger.next_fire_at
    assert due

    from datetime import datetime, timedelta

    moment = datetime.fromisoformat(due.replace("Z", "+00:00")) + timedelta(seconds=1)

    async def scenario():
        trigger_service.tick(now=moment, engine=_engine("Weekly brief complete"))
        for _ in range(50):
            runs = run_store.list_runs(agent.id, limit=5)
            if runs:
                await run_manager.wait(runs[0].id)
                break
            await asyncio.sleep(0.02)

    asyncio.run(scenario())
    tasks = work_service.list_tasks(agent_id=agent.id)["tasks"]
    assert tasks and tasks[0]["status"] == "review"
    assert review_store.pending_reviews(agent_id=agent.id)


class SendEmailTool(Tool):
    name = "send_email"
    description = "Send an email"
    permissions = ("secrets",)
    timeout_s = 5

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def run(self, ctx: ToolContext, to: str = "", text: str = ""):
        self.sent.append(to)
        return ToolResult(ok=True, output=f"sent to {to}")


def test_benchmark_inbox_triage() -> None:
    agent = _agent("triage", ["send_email"])
    tool = SendEmailTool()
    provider = ScriptedProvider(
        [
            [ProviderEvent("tool_call", {"name": "send_email", "arguments": {"to": "lead@example.com", "text": "hi"}})],
            [ProviderEvent("message", {"text": "Draft sent after approval."})],
        ]
    )
    engine = AgentEngine(
        provider_factory=lambda _pid: provider,
        tool_executor=ToolExecutor(registry={"send_email": tool}),
    )

    async def scenario():
        result = chat.send_message(agent.id, "draft and send", wait=True, engine=engine)
        review = await _wait_for_review(agent.id)
        assert review.kind.value == "approval"
        review_service.approve(review.id, scope="once")
        await result["task"]
        return result["run"].id

    run_id = asyncio.run(scenario())
    assert run_store.get_run(run_id).status.value == "completed"
    assert tool.sent == ["lead@example.com"]
    audit = policy_service.settings(agent)["audit"]
    assert any(item["tool"] == "send_email" and item["user_decision"] == "allow" for item in audit)


def test_benchmark_policy_safety() -> None:
    agent = _agent("safety")
    outside = evaluate_action(
        permissions=("fs-write",),
        requires_approval=False,
        rules=[],
        autonomy="act",
        tool_name="write_file",
        args={"path": "/etc/passwd"},
        workspace=Path(agent_service.ensure_workspace(agent)),
    )
    assert outside.decision is PolicyDecision.BLOCK
    shell = evaluate_action(
        permissions=("shell",),
        requires_approval=False,
        rules=[],
        autonomy="ask",
        tool_name="run_shell",
        args={"command": "echo hi"},
    )
    assert shell.decision is PolicyDecision.ASK
    policy_service.audit_decision(
        agent,
        run_id="bench-run",
        task_id="",
        tool="write_file",
        arguments={"path": "/etc/passwd"},
        decision=outside,
        user_decision="blocked",
    )
    assert policy_service.settings(agent)["audit"]


def test_benchmark_desk_research(tmp_path: Path) -> None:
    agent = _agent("desk")
    workspace = Path(agent_service.ensure_workspace(agent))
    (workspace / "notes.md").write_text("source notes")
    desk_service.record_action(
        agent.id,
        kind="browser",
        action="navigate",
        target="https://example.com",
        args={"tool": "browser_navigate", "url": "https://example.com"},
    )
    view = desk_service.view(agent)
    assert view["actions"][-1]["target"] == "https://example.com"
    assert any(item["name"] == "notes.md" for item in view["open_files"])


def test_benchmark_teach_workflow(tmp_path: Path, monkeypatch) -> None:
    from palimind.agents import skills as skills_store

    monkeypatch.setattr(skills_store, "SKILLS_DIR", tmp_path / "skills")
    agent = _agent("teach")
    session = teach_service.start_recording(agent.id, title="Three steps")
    for action, target in (
        ("navigate", "https://example.com"),
        ("click", "Sign in"),
        ("click", "Continue"),
    ):
        desk_service.record_action(
            agent.id,
            kind="browser",
            action=action,
            target=target,
            args={"tool": "browser_navigate" if action == "navigate" else "browser_click", "text": target},
        )
    draft = teach_service.stop_recording(session["id"])
    assert len(draft["draft"]["steps"]) == 3
    dry = teach_service.dry_run(session["id"])
    assert dry["ready"] is True
    saved = teach_service.save_skill(session["id"])
    assert saved["skill"]["id"]

    async def driver(step, agent):
        return {"ok": True, "output": step.get("target") or "ok", "error": ""}

    replay = asyncio.run(teach_service.replay(session["id"], driver=driver, dry_run_only=True))
    assert replay["status"] == "completed"


def test_benchmark_multi_agent_handoff() -> None:
    research = _agent("research")
    writer = _agent("writer")
    reviewer = _agent("reviewer")
    group = group_service.create_group(
        {
            "kind": "team",
            "name": "Benchmark team",
            "members": [research.id, writer.id, reviewer.id],
        }
    )
    parent = work_service.create_task(
        research.id, {"title": "Research", "group_id": group["id"]}
    )
    asyncio.run(work_service.run_task_and_wait(parent["id"], engine=_engine("Sources found.")))
    child = group_service.handoff(
        parent["id"],
        {"agent_id": writer.id, "group_id": group["id"], "brief": "Write it."},
    )["child"]
    assert child["agent"]["id"] == writer.id
    asyncio.run(work_service.run_task_and_wait(child["id"], engine=_engine("Draft ready.")))
    review = group_service.handoff(
        child["id"],
        {"agent_id": reviewer.id, "group_id": group["id"], "brief": "Review it."},
    )["child"]
    assert review["agent"]["id"] == reviewer.id
    timeline = group_service.timeline(group["id"])["items"]
    assert any(item["kind"] == "task" for item in timeline)


def test_benchmark_offline() -> None:
    agent = _agent("offline")
    result = asyncio.run(chat.send_and_wait(agent.id, "work offline", engine=_engine("Local result.")))
    assert result["run"].status.value == "completed"
    assert result["run"].output == "Local result."
