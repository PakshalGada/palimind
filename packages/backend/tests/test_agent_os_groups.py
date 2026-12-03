"""Phase 7 contracts: groups, timelines, handoff and memory."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from palimind.agent_os.engine.loop import AgentEngine
from palimind.agent_os.engine.providers.fake import ScriptedProvider
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import groups as group_service
from palimind.agent_os.services import memory as memory_service
from palimind.agent_os.services import work as work_service
from palimind.agent_os.store import schema as schema_store
from palimind.agents.providers.base import ProviderEvent
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    yield
    schema_store.reset_for_tests()
    state_store._initialised.clear()


def _agent(name: str):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "instructions": "Be brief.",
            "model": {"provider": "fake", "model": "fake"},
            "capabilities": {"tool_packs": ["custom"], "tools": []},
        }
    )


def _engine(text: str = "Research complete.") -> AgentEngine:
    provider = ScriptedProvider([[ProviderEvent("message", {"text": text})]])
    return AgentEngine(provider_factory=lambda _pid: provider)


def test_group_members_messages_tasks_and_timeline() -> None:
    research = _agent("research")
    writer = _agent("writer")
    group = group_service.create_group(
        {
            "kind": "team",
            "name": "Launch team",
            "purpose": "Ship the brief",
            "lead_agent_id": research.id,
            "members": [research.id, writer.id],
        }
    )
    assert group["lead"]["id"] == research.id
    assert {item["agent"]["id"] for item in group["members"]} == {research.id, writer.id}
    assert next(item for item in group["members"] if item["agent_id"] == research.id)["role"] == "lead"

    message = group_service.post_message(group["id"], {"text": "Kickoff"})
    assert message["content"] == "Kickoff"
    assert group_service.list_messages(group["id"])[0]["author"]["display_name"] == "You"

    task = group_service.create_group_task(
        group["id"], {"title": "Draft brief", "brief": "Write it", "agent_id": writer.id}
    )
    assert task["agent"]["id"] == writer.id
    tasks = group_service.list_group_tasks(group["id"])
    assert tasks[0]["id"] == task["id"]

    assigned = group_service.assign_task(group["id"], task["id"], research.id)
    assert assigned["agent"]["id"] == research.id

    timeline = group_service.timeline(group["id"])["items"]
    assert any(item["kind"] == "message" for item in timeline)
    assert any(item["kind"] == "task" for item in timeline)
    assert any("now owns" in item.get("text", "") for item in timeline if item["kind"] == "message")


def test_handoff_carries_evidence_and_visible_ownership() -> None:
    research = _agent("research")
    writer = _agent("writer")
    reviewer = _agent("reviewer")
    group = group_service.create_group(
        {
            "kind": "team",
            "name": "Handoff team",
            "members": [research.id, writer.id, reviewer.id],
        }
    )
    parent = work_service.create_task(
        research.id,
        {"title": "Research", "brief": "Collect sources", "group_id": group["id"]},
    )
    asyncio.run(
        work_service.run_task_and_wait(
            parent["id"], engine=_engine("Found three sources.")
        )
    )
    child = group_service.handoff(
        parent["id"],
        {
            "agent_id": writer.id,
            "group_id": group["id"],
            "brief": "Write the brief from these sources.",
            "title": "Write brief",
        },
    )
    task = child["child"]
    assert task["agent"]["id"] == writer.id
    assert task["parent_task_id"] == parent["id"]
    assert "Found three sources." in task["brief"]
    assert task["metadata"]["handoff"]["from_task_id"] == parent["id"]
    assert task["metadata"]["handoff"]["output"] == "Found three sources."

    asyncio.run(
        work_service.run_task_and_wait(task["id"], engine=_engine("Draft complete."))
    )
    review_handoff = group_service.handoff(
        task["id"],
        {
            "agent_id": reviewer.id,
            "group_id": group["id"],
            "brief": "Review the draft.",
            "title": "Review brief",
        },
    )
    reviewed = review_handoff["child"]
    assert reviewed["agent"]["id"] == reviewer.id
    assert reviewed["parent_task_id"] == task["id"]
    assert reviewed["metadata"]["handoff"]["output"] == "Draft complete."
    assert reviewed["metadata"]["handoff"]["from_agent_id"] == writer.id

    timeline = group_service.timeline(group["id"])["items"]
    assert any("Handoff:" in item.get("text", "") for item in timeline)
    owners = {
        item.get("owner", {}).get("id")
        for item in timeline
        if item["kind"] == "task"
    }
    assert {research.id, writer.id, reviewer.id}.issubset(owners)


def test_memory_editor_and_learning_queue() -> None:
    agent = _agent("memory")
    fact = memory_service.create_memory(
        agent.id, {"content": "Prefers concise briefs.", "type": "preference"}
    )
    assert fact["status"] == "confirmed"
    updated = memory_service.update_memory(fact["id"], {"content": "Prefers very concise briefs."})
    assert "very concise" in updated["content"]

    pending = memory_service.create_memory(
        agent.id, {"content": "Always use APA citations.", "type": "preference", "status": "pending"}
    )
    assert memory_service.learning_queue(agent.id)[0]["id"] == pending["id"]
    confirmed = memory_service.confirm_memory(pending["id"])
    assert confirmed["status"] == "confirmed"
    assert memory_service.learning_queue(agent.id) == []

    other = memory_service.create_memory(
        agent.id, {"content": "Temporary.", "status": "pending"}
    )
    assert memory_service.dismiss_memory(other["id"])["dismissed"] is True

    memory_service.create_memory(
        agent.id, {"content": "Prefers very concise briefs.", "type": "preference"}
    )
    result = memory_service.consolidate(agent.id)
    assert result["removed"] >= 1
    remaining = [
        item
        for item in memory_service.list_memory(agent.id)
        if item["content"] == "Prefers very concise briefs."
    ]
    assert len(remaining) == 1
