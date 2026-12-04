"""Agent OS v2 waits and routine wake contracts."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.agent_os.domain.errors import ValidationError
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import triggers as trigger_service
from palimind.agent_os.services import waits as wait_service
from palimind.agent_os.store import schema as schema_store
from palimind.agent_os.store import work as work_store
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_TRIGGERS", "0")
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    yield
    schema_store.reset_for_tests()
    state_store._initialised.clear()


def _agent(name: str = "waiter"):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "model": {"provider": "fake", "model": "fake"},
            "capabilities": {"tool_packs": ["custom"]},
        }
    )


def test_waits_open_list_close_and_cap() -> None:
    agent = _agent()
    wait = wait_service.open_wait(agent.id, "Wait for the build")
    assert wait["status"] == "open"
    assert wait_service.list_waits(agent.id, status="open")[0]["id"] == wait["id"]
    closed = wait_service.close_wait(agent.id, wait["id"])
    assert closed["status"] == "closed"
    for index in range(wait_service.MAX_OPEN_WAITS):
        wait_service.open_wait(agent.id, f"wait {index}")
    try:
        wait_service.open_wait(agent.id, "one too many")
    except ValidationError:
        pass
    else:  # pragma: no cover - the cap must fire
        raise AssertionError("wait cap was not enforced")


def test_routine_fire_wakes_an_open_wait() -> None:
    agent = _agent("woken")
    wait = wait_service.open_wait(agent.id, "Continue after the build")
    trigger = trigger_service.create_trigger(
        agent.id,
        {
            "schedule": "every 15 minutes",
            "template": "Check the build.",
            "filter": {"auto_run": False},
        },
    )
    task = trigger_service.run_now(trigger["id"])
    assert task is not None
    stored = work_store.require_task(task["id"])
    assert wait["id"] in stored.metadata["woken_waits"]
    waits = wait_service.list_waits(agent.id, status="woken")
    assert waits[0]["id"] == wait["id"]
    assert "Continue after the build" in stored.brief
