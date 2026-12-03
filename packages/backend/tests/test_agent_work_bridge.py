"""Board task ↔ agent lane bridge and legacy schedule migration."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.agents import routines, tasks
from palimind.agents import task_bridge, schedule_migration
from palimind.agents.catalog import AgentDefinition
from palimind.agents.registry import get_registry
from palimind.storage import state_store
from palimind.storage import task_store as board_store


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    import palimind.agents.catalog as catalog

    monkeypatch.setattr(catalog, "GLOBAL_AGENTS_DIR", tmp_path / "agents")
    state_store._initialised.clear()
    registry = get_registry()
    registry._by_id = {}
    registry._by_name = {}
    task_bridge._MIGRATION_DONE = False
    schedule_migration._MIGRATION_DONE = False
    yield registry
    registry._by_id = {}
    registry._by_name = {}
    state_store._initialised.clear()


def _agent(registry, name: str, **kwargs):
    return registry.create(AgentDefinition.new(name, **kwargs))


def test_lane_completion_mirrors_to_board_task(isolated) -> None:
    agent = _agent(isolated, "bridge-bot")
    board = board_store.create_task(
        {
            "agent_id": agent.id,
            "agent_name": agent.name,
            "title": "Write the brief",
            "prompt": "Write a brief.",
            "status": "todo",
        }
    )
    lane = tasks.create_task(
        agent.id,
        "Write the brief",
        input_text="Write a brief.",
        board_task_id=board["id"],
    )
    assert lane["board_task_id"] == board["id"]

    tasks.mark_running(lane["id"])
    assert board_store.get_task(board["id"])["status"] == "in_progress"

    tasks.complete_task(lane["id"], "Brief complete.")
    updated = board_store.get_task(board["id"])
    assert updated["status"] == "completed"
    assert updated["output"] == "Brief complete."
    assert updated["metadata"]["lane_id"] == lane["id"]


def test_unlinked_lane_is_backfilled_into_a_board_task(isolated) -> None:
    agent = _agent(isolated, "legacy-bot")
    lane = tasks.create_task(agent.id, "Old work", input_text="Do the old thing.")
    created = task_bridge.migrate_unlinked_lanes()
    assert created == 1
    board_tasks = board_store.list_tasks()
    assert len(board_tasks) == 1
    board = board_tasks[0]
    assert board["title"] == "Old work"
    assert board["metadata"]["lane_id"] == lane["id"]
    assert tasks.get_task(lane["id"])["board_task_id"] == board["id"]
    # Idempotent after the first pass.
    assert task_bridge.migrate_unlinked_lanes() == 0


def test_board_task_run_creates_a_linked_lane(isolated, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    import palimind.api_server as server
    import palimind.agents.tasks_api as tasks_api

    agent = _agent(isolated, "board-bot")
    monkeypatch.setattr(
        tasks_api,
        "_queue_task",
        lambda agent_id, task, input_text: {"queue_item": {"id": "queue-1"}},
    )
    http = TestClient(server.app)
    created = http.post(
        "/api/tasks",
        json={
            "agent_id": agent.id,
            "title": "Write the brief",
            "prompt": "Write a brief.",
            "status": "todo",
        },
    ).json()["task"]
    result = http.post(
        f"/api/tasks/{created['id']}/run", json={"input": "Write the brief."}
    ).json()
    assert result["status"] == "started"
    assert result["lane"]["board_task_id"] == created["id"]
    detail = http.get(f"/api/tasks/{created['id']}").json()["task"]
    assert detail["status"] == "in_progress"
    assert detail["lane"]["id"] == result["lane"]["id"]


def test_legacy_scheduled_agent_moves_to_a_routine(isolated) -> None:
    agent = _agent(
        isolated,
        "scheduled-bot",
        run_mode="scheduled",
        schedule="0 9 * * *",
        goal="Post the morning brief.",
    )
    created = schedule_migration.migrate_agent_schedules()
    assert created == 1
    moved = isolated.get_by_id(agent.id)
    assert moved.schedule_routine_id
    items = routines.list_routines()
    assert len(items) == 1
    routine = items[0]
    assert routine["target_id"] == agent.id
    assert routine["schedule"] == "0 9 * * *"
    assert "morning brief" in routine["input"]
    # A second startup does not duplicate the routine.
    assert schedule_migration.migrate_agent_schedules() == 0
    assert len(routines.list_routines()) == 1
