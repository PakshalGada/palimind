"""Agent deletion removes every related v2, browser and shared-data record."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from palimind.agent_os.domain.models import utc_now
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.store import schema
from palimind.agents import browser_profiles, shared_data
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    state_store._initialised.clear()
    schema.reset_for_tests()
    yield
    schema.reset_for_tests()
    state_store._initialised.clear()


def _agent(name: str):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": ["custom"]},
        }
    )


def _count(table: str, where: str, args: tuple = ()) -> int:
    conn = schema.ensure_schema()
    try:
        return int(
            conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}", args).fetchone()[0]
        )
    finally:
        conn.close()


def _seed(agent_id: str) -> None:
    now = utc_now()
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_goals(id, agent_id, title, created_at) "
                "VALUES ('goal-del', ?, 'Goal', ?)",
                (agent_id, now),
            )
            conn.execute(
                "INSERT INTO agent_os_tasks(id, agent_id, title, created_at, updated_at) "
                "VALUES ('task-del', ?, 'Task', ?, ?)",
                (agent_id, now, now),
            )
            conn.execute(
                "INSERT INTO agent_os_threads(id, agent_id, created_at, updated_at) "
                "VALUES ('thread-del', ?, ?, ?)",
                (agent_id, now, now),
            )
            conn.execute(
                "INSERT INTO agent_os_messages(id, thread_id, content, created_at) "
                "VALUES ('msg-del', 'thread-del', 'hello', ?)",
                (now,),
            )
            conn.execute(
                "INSERT INTO agent_os_memory(id, agent_id, content, created_at) "
                "VALUES ('mem-del', ?, 'remember', ?)",
                (agent_id, now),
            )
            conn.execute(
                "INSERT INTO agent_os_triggers(id, target_type, target_id, created_at) "
                "VALUES ('trig-del', 'agent', ?, ?)",
                (agent_id, now),
            )
            conn.execute(
                "INSERT INTO agent_os_triggers(id, target_type, target_id, created_at) "
                "VALUES ('trig-goal', 'goal', 'goal-del', ?)",
                (now,),
            )
            conn.execute(
                "INSERT INTO agent_os_trigger_fires(trigger_id, scheduled_for, fired_at) "
                "VALUES ('trig-del', '2026-01-01T00:00:00Z', ?)",
                (now,),
            )
            conn.execute(
                "INSERT INTO agent_os_routine_flows(id, routine_id, target_agent_id, created_at) "
                "VALUES ('flow-del', 'trig-del', 'other-agent', ?)",
                (now,),
            )
            conn.execute(
                "INSERT INTO agent_os_webhook_receipts(route_id, delivery_id, created_at) "
                "VALUES ('trig-del', 'delivery-batch', ?)",
                (now,),
            )
            conn.execute(
                "INSERT INTO agent_os_deliveries(id, agent_id, idempotency_key, created_at) "
                "VALUES ('delivery-del', ?, 'delivery-del', ?)",
                (agent_id, now),
            )
            conn.execute(
                "INSERT INTO agent_os_delivery_meta(delivery_id, request_id, parent_agent_id, "
                "parent_thread_id) VALUES ('delivery-del', 'req-del', ?, 'thread-del')",
                (agent_id,),
            )
            conn.execute(
                "INSERT INTO agent_os_delivery_batches(request_id, parent_agent_id, "
                "parent_thread_id, created_at) VALUES ('req-del', ?, 'thread-del', ?)",
                (agent_id, now),
            )
            conn.execute(
                "INSERT INTO agent_os_waits(id, agent_id, created_at) VALUES ('wait-del', ?, ?)",
                (agent_id, now),
            )
            conn.execute(
                "INSERT INTO agent_os_desk_state(agent_id, updated_at) VALUES (?, ?)",
                (agent_id, now),
            )
            conn.execute(
                "INSERT INTO agent_os_desk_actions(id, agent_id, created_at) "
                "VALUES ('desk-del', ?, ?)",
                (agent_id, now),
            )
            conn.execute(
                "INSERT INTO agent_os_teach_sessions(id, agent_id, created_at, updated_at) "
                "VALUES ('teach-del', ?, ?, ?)",
                (agent_id, now, now),
            )
            conn.execute(
                "INSERT INTO agent_os_subagents(id, parent_run_id, parent_agent_id, "
                "child_agent_id, created_at) VALUES ('sub-del', 'run-del', ?, 'child', ?)",
                (agent_id, now),
            )
            conn.execute(
                "INSERT INTO agent_os_policy_audit(id, agent_id, created_at) "
                "VALUES ('audit-del', ?, ?)",
                (agent_id, now),
            )
            conn.execute(
                "INSERT INTO agent_os_group_reads(group_id, member_id, updated_at) "
                "VALUES ('group-del', ?, ?)",
                (agent_id, now),
            )
            conn.execute(
                "INSERT INTO agent_os_imports(source, legacy_key, target_id, created_at) "
                "VALUES ('legacy', 'key-del', ?, ?)",
                (agent_id, now),
            )
            conn.execute(
                "INSERT INTO agent_os_groups(id, name, members, lead_agent_id, created_at) "
                "VALUES ('group-del', 'Group', ?, ?, ?)",
                (
                    json.dumps(
                        [
                            {"agent_id": agent_id, "role": "lead"},
                            {"agent_id": "other-agent", "role": "member"},
                        ]
                    ),
                    agent_id,
                    now,
                ),
            )
    finally:
        conn.close()


def test_delete_agent_purges_all_related_records() -> None:
    owner = _agent("purge-owner")
    other = _agent("purge-other")
    _seed(owner.id)
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_group_members(group_id, agent_id, joined_at) "
                "VALUES ('group-del', ?, ?)",
                (owner.id, utc_now()),
            )
            conn.execute(
                "INSERT INTO agent_os_tasks(id, agent_id, title, created_at, updated_at) "
                "VALUES ('task-keep', ?, 'Keep', ?, ?)",
                (other.id, utc_now(), utc_now()),
            )
    finally:
        conn.close()

    profile = browser_profiles.create_profile("Purge profile")
    browser_profiles.sync_tabs(
        profile["id"],
        [{"id": "tab-del", "url": "https://example.com", "title": "Del"}],
        agent_id=owner.id,
    )
    browser_profiles.request_takeover(owner.id, tab_id="tab-del")
    shared_data.create_table("purge_owned", {"name": "text"}, agent_id=owner.id)
    shared_data.create_table("keep_owned", {"name": "text"}, agent_id=other.id)

    assert agent_service.delete_agent(owner.id) is True

    from palimind.agent_os.store import agents as agent_store

    assert agent_store.get_agent(owner.id) is None
    assert _count("agent_os_goals", "agent_id = ?", (owner.id,)) == 0
    assert _count("agent_os_tasks", "agent_id = ?", (owner.id,)) == 0
    assert _count("agent_os_threads", "agent_id = ?", (owner.id,)) == 0
    assert _count("agent_os_messages", "id = 'msg-del'") == 0
    assert _count("agent_os_memory", "agent_id = ?", (owner.id,)) == 0
    assert _count("agent_os_triggers", "id IN ('trig-del', 'trig-goal')") == 0
    assert _count("agent_os_trigger_fires", "trigger_id = 'trig-del'") == 0
    assert _count("agent_os_routine_flows", "id = 'flow-del'") == 0
    assert _count("agent_os_webhook_receipts", "route_id = 'trig-del'") == 0
    assert _count("agent_os_deliveries", "id = 'delivery-del'") == 0
    assert _count("agent_os_delivery_meta", "delivery_id = 'delivery-del'") == 0
    assert _count("agent_os_delivery_batches", "request_id = 'req-del'") == 0
    assert _count("agent_os_waits", "id = 'wait-del'") == 0
    assert _count("agent_os_desk_state", "agent_id = ?", (owner.id,)) == 0
    assert _count("agent_os_desk_actions", "id = 'desk-del'") == 0
    assert _count("agent_os_teach_sessions", "id = 'teach-del'") == 0
    assert _count("agent_os_subagents", "id = 'sub-del'") == 0
    assert _count("agent_os_policy_audit", "id = 'audit-del'") == 0
    assert _count("agent_os_group_reads", "member_id = ?", (owner.id,)) == 0
    assert _count("agent_os_imports", "legacy_key = 'key-del'") == 0
    assert _count("agent_os_group_members", "agent_id = ?", (owner.id,)) == 0

    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT members, lead_agent_id FROM agent_os_groups WHERE id = 'group-del'"
        ).fetchone()
    finally:
        conn.close()
    members = json.loads(row["members"])
    assert [item["agent_id"] for item in members] == ["other-agent"]
    assert row["lead_agent_id"] == "other-agent"

    assert browser_profiles.list_tabs(agent_id=owner.id) == []
    assert browser_profiles.tab_controller("tab-del") is None
    assert browser_profiles.list_takeovers(owner.id) == []

    tables = {item["name"] for item in shared_data.list_tables()}
    assert "purge_owned" not in tables
    assert "keep_owned" in tables

    # The other agent and its own task remain untouched.
    assert agent_store.get_agent(other.id) is not None
    assert _count("agent_os_tasks", "id = 'task-del'") == 0
    assert _count("agent_os_tasks", "id = 'task-keep'") == 1


def test_delete_unknown_agent_is_a_noop() -> None:
    assert agent_service.delete_agent("missing-agent") is False
