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


def test_group_routing_is_deterministic() -> None:
    lead = _agent("lead")
    writer = _agent("writer")
    group = group_service.create_group(
        {
            "kind": "channel",
            "name": "Routing",
            "lead_agent_id": lead.id,
            "members": [lead.id, writer.id],
        }
    )
    explicit = group_service.route_message(group["id"], {"agent_id": writer.id})
    assert explicit["reason"] == "explicit_recipient"
    assert explicit["agent_id"] == writer.id

    task = group_service.create_group_task(
        group["id"], {"title": "Only task", "brief": "Do it", "agent_id": writer.id}
    )
    by_task = group_service.route_message(group["id"], {"task_id": task["id"]})
    assert by_task["reason"] == "existing_task"
    assert by_task["agent_id"] == writer.id

    reply = group_service.post_message(
        group["id"],
        {"text": "From writer", "author_kind": "agent", "author_id": writer.id},
    )
    by_reply = group_service.route_message(group["id"], {"reply_to": reply["id"]})
    assert by_reply["reason"] == "reply_author"
    assert by_reply["agent_id"] == writer.id

    work_service.close_task(task["id"])
    by_lead = group_service.route_message(group["id"], {"text": "Who takes this?"})
    assert by_lead["reason"] == "lead_routing"
    assert by_lead["needs_model_decision"] is True

    solo = _agent("solo")
    one = group_service.create_group(
        {"kind": "channel", "name": "Solo", "members": [solo.id]}
    )
    by_member = group_service.route_message(one["id"], {"text": "Only one"})
    assert by_member["reason"] == "sole_available_member"
    assert by_member["agent_id"] == solo.id


def test_group_receipts_make_commands_idempotent() -> None:
    agent = _agent("receipts")
    group = group_service.create_group(
        {"kind": "channel", "name": "Receipts", "members": [agent.id]}
    )
    first = group_service.post_message(
        group["id"], {"text": "Hello", "operation_id": "op-message"}
    )
    again = group_service.post_message(
        group["id"], {"text": "Hello", "operation_id": "op-message"}
    )
    assert again["id"] == first["id"]
    assert again["duplicate"] is True

    task = group_service.create_group_task(
        group["id"],
        {"title": "Once", "brief": "Do it once", "operation_id": "op-task"},
    )
    duplicate = group_service.create_group_task(
        group["id"],
        {"title": "Once", "brief": "Do it once", "operation_id": "op-task"},
    )
    assert duplicate["id"] == task["id"]


def test_task_revision_blocks_a_stale_assignment() -> None:
    from palimind.agent_os.domain.errors import ConflictError

    first = _agent("first")
    second = _agent("second")
    group = group_service.create_group(
        {"kind": "channel", "name": "Revisions", "members": [first.id, second.id]}
    )
    task = group_service.create_group_task(
        group["id"], {"title": "Revise", "brief": "First pass", "agent_id": first.id}
    )
    assigned = group_service.assign_task(group["id"], task["id"], second.id, expected_revision=1)
    assert assigned["agent"]["id"] == second.id
    assert assigned["metadata"]["revision"] == 2

    try:
        group_service.assign_task(group["id"], task["id"], first.id, expected_revision=1)
    except ConflictError:
        pass
    else:  # pragma: no cover - the guard must fire
        raise AssertionError("stale revision was accepted")


def test_channel_dispatch_posts_message_and_owns_task() -> None:
    owner = _agent("owner")
    channel = group_service.create_group(
        {"kind": "channel", "name": "Dispatch", "members": [owner.id]}
    )
    first = group_service.dispatch_message(
        channel["id"], {"text": "Ship the release notes", "operation_id": "dispatch-1"}
    )
    assert first["message"]["content"] == "Ship the release notes"
    assert first["task"]["agent"]["id"] == owner.id
    assert first["task"]["metadata"]["channel"] is True
    assert first["task"]["metadata"]["auto_run"] is True
    assert first["task"]["status"] == "queued"
    assert first["route"]["reason"] == "sole_available_member"

    duplicate = group_service.dispatch_message(
        channel["id"], {"text": "Ship the release notes", "operation_id": "dispatch-1"}
    )
    assert duplicate["duplicate"] is True
    assert duplicate["task"]["id"] == first["task"]["id"]
    assert len(group_service.list_messages(channel["id"])) == 1


def test_channel_results_are_posted_and_multi_member_replies_aggregate() -> None:
    first = _agent("first")
    second = _agent("second")
    channel = group_service.create_group(
        {
            "kind": "channel",
            "name": "Aggregate",
            "lead_agent_id": first.id,
            "members": [first.id, second.id],
        }
    )
    one = group_service.dispatch_message(
        channel["id"],
        {
            "text": "Check the build",
            "agent_id": first.id,
            "request_id": "req-build",
        },
    )
    two = group_service.dispatch_message(
        channel["id"],
        {
            "text": "Check the build",
            "agent_id": second.id,
            "request_id": "req-build",
        },
    )
    asyncio.run(
        work_service.run_task_and_wait(one["task"]["id"], engine=_engine("First says green."))
    )
    messages = [item["content"] for item in group_service.list_messages(channel["id"])]
    assert "First says green." in messages
    assert not any(item.startswith("Replies to request") for item in messages)

    asyncio.run(
        work_service.run_task_and_wait(two["task"]["id"], engine=_engine("Second says green too."))
    )
    messages = [item["content"] for item in group_service.list_messages(channel["id"])]
    assert "Second says green too." in messages
    combined = [item for item in messages if item.startswith("Replies to request")]
    assert combined
    assert "First says green." in combined[0]
    assert "Second says green too." in combined[0]


def test_channel_lifecycle_stops_resumes_archives_and_restores() -> None:
    owner = _agent("lifecycle")
    channel = group_service.create_group(
        {"kind": "channel", "name": "Lifecycle", "members": [owner.id]}
    )
    group_service.dispatch_message(channel["id"], {"text": "Start work"})
    stopped = group_service.stop_channel(channel["id"])
    assert stopped["group"]["status"] == "paused"
    try:
        group_service.dispatch_message(channel["id"], {"text": "More work"})
    except Exception as exc:
        assert "resume" in str(exc).lower() or "paused" in str(exc).lower()
    else:  # pragma: no cover - the guard must fire
        raise AssertionError("paused channel accepted work")

    assert group_service.resume_channel(channel["id"])["group"]["status"] == "active"
    archived = group_service.archive_channel(channel["id"])
    assert archived["group"]["status"] == "archived"
    assert group_service.restore_channel(channel["id"])["group"]["status"] == "active"


def test_channel_read_positions_and_unread_counts() -> None:
    first = _agent("reader")
    second = _agent("other")
    channel = group_service.create_group(
        {"kind": "channel", "name": "Reads", "members": [first.id, second.id]}
    )
    one = group_service.post_message(channel["id"], {"text": "one"})
    group_service.post_message(channel["id"], {"text": "two"})
    group_service.post_message(channel["id"], {"text": "three"})

    group_service.mark_read(channel["id"], first.id, one["id"])
    positions = {item["member_id"]: item for item in group_service.read_positions(channel["id"])}
    assert positions[first.id]["unread"] == 2
    assert positions[second.id]["unread"] == 3
    group_service.mark_read(channel["id"], first.id, "")
    positions = {item["member_id"]: item for item in group_service.read_positions(channel["id"])}
    assert positions[first.id]["unread"] == 3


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
