"""Phase 5 contracts: schedules, triggers, standing goals and firing."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from palimind.agent_os.domain.models import TaskStatus
from palimind.agent_os.engine.loop import AgentEngine
from palimind.agent_os.engine.providers.fake import ScriptedProvider
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat, run_manager
from palimind.agent_os.services import reviews as review_service
from palimind.agent_os.services import triggers as trigger_service
from palimind.agent_os.services import work as work_service
from palimind.agent_os.store import reviews as review_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import schema as schema_store
from palimind.agent_os.store import triggers as trigger_store
from palimind.agent_os.store import work as work_store
from palimind.agent_os.triggers import schedule
from palimind.agents.providers.base import ProviderEvent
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


def _engine(text: str = "Scheduled result.") -> AgentEngine:
    provider = ScriptedProvider([[ProviderEvent("message", {"text": text})]])
    return AgentEngine(provider_factory=lambda _pid: provider)


def test_schedule_parsing() -> None:
    after = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)  # Monday
    assert schedule.next_fire("15m", after) == after + timedelta(minutes=15)
    assert schedule.next_fire("every 2h", after) == after + timedelta(hours=2)
    assert schedule.next_fire("0 9 * * 1", after) == datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
    assert schedule.next_fire("2027-01-01T00:00:00Z", after) == datetime(2027, 1, 1, tzinfo=UTC)
    assert schedule.next_fire("2020-01-01T00:00:00Z", after) is None
    assert schedule.describe("15m") == "every 15m"
    assert schedule.describe("0 9 * * 1").startswith("cron")


def test_trigger_tick_creates_task_and_outcome_review() -> None:
    agent = _agent()
    trigger = trigger_service.create_trigger(
        agent.id,
        {
            "kind": "schedule",
            "schedule": "15m",
            "template": "Write the weekly brief",
            "filter": {"auto_run": False},
        },
    )
    assert trigger["next_fire_at"]

    due = datetime.fromisoformat(trigger["next_fire_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
    fired = trigger_service.tick(now=due, engine=_engine())
    assert len(fired) == 1
    task = fired[0]
    assert task["status"] == TaskStatus.QUEUED.value
    assert task["origin"] == "trigger"

    result = asyncio.run(
        work_service.run_task_and_wait(task["id"], engine=_engine("Here is the brief"))
    )
    assert result["task"]["status"] == "review"
    pending = review_store.pending_reviews(agent_id=agent.id)
    assert pending and pending[0].kind.value == "outcome"
    history = trigger_store.fire_history(trigger["id"])
    assert history and history[0]["task_id"] == task["id"]


def test_scheduled_trigger_auto_runs_to_review() -> None:
    agent = _agent()
    trigger = trigger_service.create_trigger(
        agent.id,
        {
            "kind": "schedule",
            "schedule": "15m",
            "template": "Write the weekly brief",
            "filter": {"auto_run": True},
        },
    )
    due = datetime.fromisoformat(trigger["next_fire_at"].replace("Z", "+00:00")) + timedelta(seconds=1)

    async def scenario() -> str:
        trigger_service.tick(now=due, engine=_engine("Scheduled brief"))
        for _ in range(50):
            runs = run_store.list_runs(agent.id, limit=5)
            if runs:
                run = await run_manager.wait(runs[0].id, timeout=5)
                return run.status.value
            await asyncio.sleep(0.02)
        raise AssertionError("trigger did not start a run")

    assert asyncio.run(scenario()) == "completed"
    tasks = work_service.list_tasks(agent_id=agent.id)["tasks"]
    assert tasks and tasks[0]["status"] == "review"
    assert review_store.pending_reviews(agent_id=agent.id)


def test_trigger_dedupe_and_quiet_hours() -> None:
    agent = _agent()
    trigger = trigger_service.create_trigger(
        agent.id,
        {
            "kind": "schedule",
            "schedule": "15m",
            "template": "Ping",
            "filter": {"auto_run": False},
        },
    )
    due = datetime.fromisoformat(trigger["next_fire_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
    trigger_service.tick(now=due)
    trigger_store.update_trigger(
        trigger_store.require_trigger(trigger["id"])
    )
    # Put the same occurrence back to prove dedupe.
    row = trigger_store.require_trigger(trigger["id"])
    row.next_fire_at = trigger["next_fire_at"]
    trigger_store.update_trigger(row)
    trigger_service.tick(now=due)
    tasks = work_service.list_tasks(agent_id=agent.id)["tasks"]
    assert len(tasks) == 1

    quiet = trigger_service.create_trigger(
        agent.id,
        {
            "kind": "schedule",
            "schedule": "15m",
            "template": "Quiet",
            "filter": {"auto_run": False},
            "quiet_hours": {"start": "00:00", "end": "23:59"},
        },
    )
    quiet_due = datetime.fromisoformat(quiet["next_fire_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
    assert trigger_service.tick(now=quiet_due) == []
    history = trigger_store.fire_history(quiet["id"])
    assert history and history[0]["status"] == "skipped"


def test_missed_policy_skips_old_occurrences() -> None:
    agent = _agent()
    trigger = trigger_service.create_trigger(
        agent.id,
        {
            "kind": "schedule",
            "schedule": "1h",
            "template": "Late",
            "filter": {"auto_run": False},
            "missed_run_policy": "skip",
        },
    )
    row = trigger_store.require_trigger(trigger["id"])
    row.next_fire_at = (datetime.now(UTC) - timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    trigger_store.update_trigger(row)
    assert trigger_service.tick(now=datetime.now(UTC)) == []
    history = trigger_store.fire_history(trigger["id"])
    assert history and history[0]["status"] == "skipped"


def test_standing_goal_creates_a_goal_trigger() -> None:
    agent = _agent()
    goal = work_service.create_goal(
        agent.id,
        {
            "title": "Weekly AI brief",
            "intent": "Watch papers",
            "cadence": "cron",
            "schedule": "0 9 * * 1",
        },
    )
    assert goal["trigger_id"]
    triggers = trigger_service.list_triggers(agent.id)
    assert triggers and triggers[0]["target_type"] == "goal"
    assert triggers[0]["target_id"] == goal["id"]
    refreshed = work_store.require_goal(goal["id"])
    assert refreshed.trigger_id
    assert refreshed.next_review_at


def test_manual_run_webhook_and_watcher() -> None:
    agent = _agent()
    manual = trigger_service.create_trigger(
        agent.id,
        {"kind": "manual", "template": "Manual work", "filter": {"auto_run": False}},
    )
    task = trigger_service.run_now(manual["id"])
    assert task and task["status"] == "queued"

    webhook = trigger_service.create_trigger(
        agent.id,
        {
            "kind": "webhook",
            "template": "Webhook work",
            "filter": {"auto_run": False, "secret": "top-secret"},
        },
    )
    body = b'{"hello": true}'
    signature = hmac.new(b"top-secret", body, hashlib.sha256).hexdigest()
    status, payload = trigger_service.handle_webhook(
        webhook["id"], body, signature=signature, delivery_id="delivery-1"
    )
    assert status == 202 and payload["status"] == "fired"
    status, payload = trigger_service.handle_webhook(
        webhook["id"], body, signature=signature, delivery_id="delivery-1"
    )
    assert status == 200 and payload["status"] == "duplicate"
    status, _ = trigger_service.handle_webhook(
        webhook["id"], body, signature="bad", delivery_id="delivery-2"
    )
    assert status == 401

    watch_dir = Path(agent_service.ensure_workspace(agent))
    watcher = trigger_service.create_trigger(
        agent.id,
        {
            "kind": "watcher",
            "template": "Folder changed",
            "filter": {"auto_run": False, "path": str(watch_dir)},
        },
    )
    trigger_service.tick_watchers(now=datetime.now(UTC))
    (watch_dir / "new.txt").write_text("hello")
    later = datetime.now(UTC) + timedelta(seconds=31)
    fired = trigger_service.tick_watchers(now=later)
    assert fired
    assert trigger_store.fire_history(watcher["id"])


def test_event_trigger_fires_from_internal_emit() -> None:
    agent = _agent()
    trigger = trigger_service.create_trigger(
        agent.id,
        {
            "kind": "event",
            "template": "On agent created",
            "filter": {"auto_run": False, "event_type": "agent.created"},
        },
    )
    tasks = trigger_service.fire_event("agent.created", {"agent_id": agent.id}, event_id="evt-1")
    assert tasks and tasks[0]["metadata"]["trigger_id"] == trigger["id"]
    assert trigger_service.fire_event("agent.created", {"agent_id": agent.id}, event_id="evt-1") == []
