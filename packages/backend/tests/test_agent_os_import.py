"""Phase 8 contracts: full legacy import, idempotency and rollback."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from palimind.agent_os.compat import legacy_import
from palimind.agent_os.domain.models import RunStatus
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import groups as group_store
from palimind.agent_os.store import memory as memory_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import schema as schema_store
from palimind.agent_os.store import threads as thread_store
from palimind.agent_os.store import work as work_store
from palimind.agents.catalog import AgentDefinition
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


def _legacy_agent() -> AgentDefinition:
    definition = AgentDefinition.new(
        "legacy-one",
        display_name="Legacy One",
        avatar_config={"type": "cat", "color": "#ff8a65", "hat": "party"},
    )
    definition.system_prompt = "Be careful"
    definition.provider = "fake"
    definition.model = "fake"
    return definition


def _seed_legacy(monkeypatch, definition: AgentDefinition) -> None:
    agent_id = definition.id
    conn = state_store.state_connection()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_chat(agent_id, seq, role, content, timestamp) VALUES (?, ?, ?, ?, ?)",
                (agent_id, 1, "user", "hello", 1000.0),
            )
            conn.execute(
                "INSERT INTO agent_chat(agent_id, seq, role, content, timestamp) VALUES (?, ?, ?, ?, ?)",
                (agent_id, 2, "assistant", "hi there", 1001.0),
            )
            conn.execute(
                "INSERT INTO runs(agent_id, run_id, value, timestamp, status) VALUES (?, ?, ?, ?, ?)",
                (
                    agent_id,
                    "legacy-run-1",
                    json.dumps({"input": "do it", "output": "done", "usage": {"prompt_tokens": 2}}),
                    1002.0,
                    "completed",
                ),
            )
            conn.execute(
                "INSERT INTO agent_tasks(id, agent_id, status, value, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    "legacy-task-1",
                    agent_id,
                    "open",
                    json.dumps({"title": "Legacy task", "input": "do the task"}),
                    1003.0,
                    1003.0,
                ),
            )
            conn.execute(
                "INSERT INTO queue_items(id, target_type, target_id, status, priority, value, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    "legacy-queue-1",
                    "task",
                    "legacy-task-1",
                    "queued",
                    0,
                    json.dumps({"agent_id": agent_id, "input": "queued work"}),
                    1004.0,
                ),
            )
            conn.execute(
                "INSERT INTO teams(id, value, updated_at) VALUES (?, ?, ?)",
                (
                    "legacy-team-1",
                    json.dumps(
                        {
                            "name": "Legacy team",
                            "purpose": "Old work",
                            "manager_agent_id": agent_id,
                            "members": [{"agent_id": agent_id, "role": "member"}],
                        }
                    ),
                    1005.0,
                ),
            )
            conn.execute(
                "INSERT INTO team_messages(team_id, seq, value, timestamp) VALUES (?, ?, ?, ?)",
                (
                    "legacy-team-1",
                    1,
                    json.dumps({"sender_id": agent_id, "content": "team hello"}),
                    1006.0,
                ),
            )
            conn.execute(
                "INSERT INTO channels(id, name, purpose, lead_agent_id, status, value, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "legacy-channel-1",
                    "Legacy channel",
                    "Old channel",
                    agent_id,
                    "active",
                    "{}",
                    1007.0,
                    1007.0,
                ),
            )
            conn.execute(
                "INSERT INTO channel_members(channel_id, agent_id, role, instructions, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                ("legacy-channel-1", agent_id, "member", "", 1007.0),
            )
            conn.execute(
                "INSERT INTO channel_messages(channel_id, seq, value, created_at) VALUES (?, ?, ?, ?)",
                (
                    "legacy-channel-1",
                    1,
                    json.dumps({"author_id": agent_id, "text": "channel hello"}),
                    1008.0,
                ),
            )
            conn.execute(
                "INSERT INTO routines(id, value, enabled, next_run, updated_at) VALUES (?, ?, ?, ?, ?)",
                (
                    "legacy-routine-1",
                    json.dumps(
                        {
                            "target_type": "agent",
                            "target_id": agent_id,
                            "run_mode": "scheduled",
                            "schedule": "0 9 * * 1",
                            "prompt": "Monday brief",
                        }
                    ),
                    1,
                    None,
                    1009.0,
                ),
            )
    finally:
        conn.close()

    monkeypatch.setattr(legacy_import, "legacy_agents", lambda: [definition])
    monkeypatch.setattr(
        "palimind.agents.goals.list_goals",
        lambda: [
            {
                "id": "legacy-goal-1",
                "agent_id": agent_id,
                "title": "Legacy goal",
                "objective": "Keep watching",
                "status": "active",
                "created_at": 1010.0,
            }
        ],
    )
    monkeypatch.setattr(
        "palimind.agents.memory.read_memory",
        lambda legacy_id: [
            {"id": "mem-1", "content": "Legacy prefers briefs.", "type": "preference", "confidence": 0.9}
        ]
        if legacy_id == agent_id
        else [],
    )


def test_dry_run_reports_without_writing(monkeypatch) -> None:
    definition = _legacy_agent()
    _seed_legacy(monkeypatch, definition)
    report = legacy_import.import_legacy(dry_run=True)
    assert report["ok"] is True
    assert report["counts"]["agents_created"] == 1
    assert report["counts"]["chats"] == 2
    assert report["counts"]["runs"] == 1
    assert report["counts"]["goals"] == 1
    assert report["counts"]["tasks"] == 2
    assert report["counts"]["groups"] == 2
    assert report["counts"]["routines"] == 1
    assert report["counts"]["memory"] == 1
    assert agent_store.list_agents() == []
    assert not report.get("backup")


def test_full_import_is_idempotent(monkeypatch) -> None:
    definition = _legacy_agent()
    _seed_legacy(monkeypatch, definition)
    report = legacy_import.import_legacy(dry_run=False)
    assert report["ok"] is True
    assert report["backup"]
    agents = agent_store.list_agents()
    assert len(agents) == 1
    # The legacy plush-bot look survives the migration into the v2 avatar dict.
    assert agents[0].avatar == {
        "kind": "bot",
        "type": "bot",
        "config": {"type": "cat", "color": "#ff8a65", "hat": "party"},
        "upload": "",
    }
    agent_id = agents[0].id
    threads = thread_store.list_threads(agent_id)
    assert any(thread.title == "[legacy] chat" for thread in threads)
    chat_thread = next(thread for thread in threads if thread.title == "[legacy] chat")
    assert [message.content for message in thread_store.list_messages(chat_thread.id)] == [
        "hello",
        "hi there",
    ]
    runs = run_store.list_runs(agent_id)
    assert runs and runs[0].status is RunStatus.COMPLETED
    assert runs[0].output == "done"
    assert work_store.list_goals(agent_id=agent_id)[0][0].title == "Legacy goal"
    tasks = work_store.list_tasks(agent_id=agent_id)[0]
    assert {task.title for task in tasks} == {"Legacy task", "queued work"}
    groups = group_store.list_groups()
    assert {group.kind.value for group in groups} == {"team", "channel"}
    assert memory_store.list_memory(agent_id)[0].content == "Legacy prefers briefs."
    assert any(
        item.kind.value == "schedule"
        for item in __import__("palimind.agent_os.store.triggers", fromlist=["list_triggers"]).list_triggers()
    )

    before = report["counts"]["existing"]
    again = legacy_import.import_legacy(dry_run=False)
    assert again["ok"] is True
    assert again["counts"]["chats"] == 0
    assert again["counts"]["runs"] == 0
    after = again["counts"]["existing"]
    assert after == before


def test_failure_rolls_back(monkeypatch) -> None:
    definition = _legacy_agent()
    _seed_legacy(monkeypatch, definition)

    def boom(*_args, **_kwargs):
        raise RuntimeError("import failed")

    monkeypatch.setattr(legacy_import, "_import_memory", boom)
    with pytest.raises(legacy_import.MigrationError) as raised:
        legacy_import.import_legacy(dry_run=False)
    assert raised.value.report.get("rolled_back") is True
    assert agent_store.list_agents() == []
