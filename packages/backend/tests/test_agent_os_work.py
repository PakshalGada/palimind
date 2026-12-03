"""Phase 3 contracts: goals, tasks, task runs and outcome reviews."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from palimind.agent_os.domain.errors import ConflictError, ValidationError
from palimind.agent_os.engine.loop import AgentEngine
from palimind.agent_os.engine.providers.fake import ScriptedProvider
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import reviews as review_service
from palimind.agent_os.services import work as work_service
from palimind.agent_os.store import reviews as review_store
from palimind.agent_os.store import schema as schema_store
from palimind.agents.providers.base import ProviderEvent
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_REVIEW_TIMEOUT", "5")
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    review_service.reset_for_tests()
    yield
    review_service.reset_for_tests()
    schema_store.reset_for_tests()
    state_store._initialised.clear()


def _agent(name: str = "alpha"):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "instructions": "Be brief.",
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": ["custom"], "tools": []},
        }
    )


def _engine(text: str = "A short result.") -> AgentEngine:
    provider = ScriptedProvider([[ProviderEvent("message", {"text": text})]])
    return AgentEngine(provider_factory=lambda _pid: provider)


def test_goal_and_task_crud_with_progress() -> None:
    agent = _agent()
    goal = work_service.create_goal(agent.id, {"title": "Weekly brief", "intent": "Stay current"})
    assert goal["title"] == "Weekly brief"
    assert goal["progress"] == 0

    task = work_service.create_task(
        agent.id, {"title": "Draft brief", "brief": "Write it", "goal_id": goal["id"]}
    )
    assert task["status"] == "backlog"
    assert task["goal"]["id"] == goal["id"]
    assert work_service.get_goal(goal["id"])["counts"]["total"] == 1

    updated = work_service.update_task(task["id"], {"title": "Draft the brief"})
    assert updated["title"] == "Draft the brief"

    with pytest.raises(ConflictError):
        work_service.move_task(task["id"], "completed")
    queued = work_service.move_task(task["id"], "queued")
    assert queued["status"] == "queued"

    with pytest.raises(ValidationError):
        work_service.create_task(agent.id, {"title": ""})


def test_task_run_creates_outcome_review_and_approve_completes_task() -> None:
    agent = _agent()
    goal = work_service.create_goal(agent.id, {"title": "Weekly brief"})
    task = work_service.create_task(
        agent.id, {"title": "Draft brief", "brief": "Write the brief", "goal_id": goal["id"]}
    )

    result = asyncio.run(work_service.run_task_and_wait(task["id"], engine=_engine("Here is the brief")))
    assert result["task"]["status"] == "review"
    assert result["run"]["status"] == "completed"
    assert work_service.get_goal(goal["id"])["progress"] == 80

    pending = review_store.pending_reviews(agent_id=agent.id)
    assert len(pending) == 1
    assert pending[0].kind.value == "outcome"
    assert pending[0].evidence["task_id"] == task["id"]

    review_service.approve(pending[0].id)
    assert work_service.get_task(task["id"])["status"] == "completed"
    assert work_service.get_goal(goal["id"])["progress"] == 100
    assert work_service.get_goal(goal["id"])["counts"]["completed"] == 1


def test_outcome_changes_creates_a_revision_task() -> None:
    agent = _agent()
    goal = work_service.create_goal(agent.id, {"title": "Weekly brief"})
    task = work_service.create_task(
        agent.id, {"title": "Draft brief", "brief": "Write it", "goal_id": goal["id"]}
    )
    asyncio.run(work_service.run_task_and_wait(task["id"], engine=_engine("First draft")))
    review = review_store.pending_reviews(agent_id=agent.id)[0]

    review_service.changes(review.id, decision="Tighten the summary and cite sources.")

    tasks = work_service.list_tasks(agent_id=agent.id, limit=20)["tasks"]
    revision = next(item for item in tasks if item["metadata"].get("redo_of") == task["id"])
    assert revision["title"].startswith("Revise:")
    assert revision["goal"]["id"] == goal["id"]
    assert revision["metadata"]["review_id"] == review.id
    assert work_service.get_task(task["id"])["status"] == "completed"


def test_outcome_approval_can_learn_a_preference() -> None:
    from palimind.agent_os.store import memory as memory_store

    agent = _agent()
    task = work_service.create_task(agent.id, {"title": "Draft", "brief": "x"})
    asyncio.run(work_service.run_task_and_wait(task["id"], engine=_engine("Done")))
    review = review_store.pending_reviews(agent_id=agent.id)[0]

    review_service.approve(review.id, preference="Always use APA citations.")
    memory = memory_store.list_memory(agent.id)
    assert memory and memory[0].type.value == "preference"
    assert "APA" in memory[0].content
    assert agent_service.home(agent.id)["memory"][0]["content"] == "Always use APA citations."


def test_close_reopen_and_reassign() -> None:
    first = _agent("first")
    second = _agent("second")
    task = work_service.create_task(first.id, {"title": "Loose task"})

    closed = work_service.close_task(task["id"])
    assert closed["status"] == "completed"
    reopened = work_service.reopen_task(task["id"])
    assert reopened["status"] == "queued"

    moved = work_service.reassign_task(task["id"], second.id)
    assert moved["agent"]["id"] == second.id

    goal = work_service.create_goal(first.id, {"title": "G"})
    attached = work_service.create_task(
        first.id, {"title": "Attached", "goal_id": goal["id"]}
    )
    with pytest.raises(ValidationError):
        work_service.reassign_task(attached["id"], second.id)


def test_goal_completion_requires_terminal_tasks_and_cursor_pages() -> None:
    agent = _agent()
    goal = work_service.create_goal(agent.id, {"title": "G"})
    work_service.create_task(agent.id, {"title": "One", "goal_id": goal["id"]})
    with pytest.raises(ConflictError):
        work_service.complete_goal(goal["id"])

    for index in range(4):
        work_service.create_task(agent.id, {"title": f"Task {index}"})
    first = work_service.list_tasks(agent_id=agent.id, limit=2)
    assert len(first["tasks"]) == 2
    assert first["next_cursor"]
    second = work_service.list_tasks(
        agent_id=agent.id, limit=2, cursor=first["next_cursor"]
    )
    first_ids = {item["id"] for item in first["tasks"]}
    assert not first_ids.intersection({item["id"] for item in second["tasks"]})
