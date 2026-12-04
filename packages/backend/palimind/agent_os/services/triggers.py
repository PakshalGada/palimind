"""Trigger use-cases: create, fire, tick, watchers, webhooks and events.

A trigger never runs an agent directly.  It creates a queued task; the task
executor may then start a run when the agent has capacity and is within budget.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from collections.abc import Callable
from datetime import UTC, datetime, tzinfo
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain.models import (
    Agent,
    TaskStatus,
    Trigger,
    TriggerKind,
    TriggerTarget,
    utc_now,
)
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import read_models
from palimind.agent_os.services import usage as usage_service
from palimind.agent_os.services import work as work_service
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import groups as group_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import triggers as trigger_store
from palimind.agent_os.store import work as work_store
from palimind.agent_os.triggers import schedule as schedule_mod

_engine_factory: Callable[[], Any] | None = None
_watcher_state: dict[str, dict[str, float]] = {}
_watcher_last_scan: dict[str, float] = {}
_IGNORED_WATCH_PARTS = {".git", "node_modules", "__pycache__", ".venv", "venv", "temp", "tmp"}

TRIGGER_SKIPPED = "trigger.skipped"


def set_engine_factory(factory: Callable[[], Any] | None) -> None:
    """Test seam: build the engine used by auto-run task execution."""
    global _engine_factory
    _engine_factory = factory


def _engine(engine: Any | None = None) -> Any:
    if engine is not None:
        return engine
    if _engine_factory is not None:
        return _engine_factory()
    from palimind.agent_os.engine.loop import AgentEngine

    return AgentEngine()


def _publish(event_type: str, data: dict[str, Any]) -> None:
    try:
        ev.publish_sync(event_type, data)
    except Exception:  # noqa: BLE001 - the row is the source of truth
        pass


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _iso(value: datetime | None) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z") if value else ""


def _target_agent(trigger: Trigger) -> Agent | None:
    if trigger.target_type == TriggerTarget.AGENT:
        return agent_store.get_agent(trigger.target_id)
    goal = work_store.get_goal(trigger.target_id)
    return agent_store.get_agent(goal.agent_id) if goal is not None else None


def _target_goal(trigger: Trigger) -> Any:
    if trigger.target_type == TriggerTarget.GOAL:
        return work_store.get_goal(trigger.target_id)
    return None


def trigger_view(trigger: Trigger) -> dict[str, Any]:
    agent = _target_agent(trigger)
    goal = _target_goal(trigger)
    return {
        **trigger.to_dict(),
        "agent": read_models.agent_ref(agent),
        "goal": (
            {"id": goal.id, "title": goal.title, "status": goal.status.value}
            if goal is not None
            else None
        ),
        "label": (trigger.template or goal.title if goal is not None else trigger.template)
        or trigger.schedule
        or trigger.kind.value,
        "schedule_label": schedule_mod.describe(trigger.schedule),
    }


def list_triggers(agent_id: str = "", *, enabled: bool | None = None) -> list[dict[str, Any]]:
    triggers = trigger_store.list_triggers(enabled=enabled, limit=500)
    if agent_id:
        goal_ids = {
            goal.id
            for goal in work_store.list_goals(agent_id=agent_id, limit=500)[0]
        }
        triggers = [
            trigger
            for trigger in triggers
            if (
                trigger.target_type == TriggerTarget.AGENT
                and trigger.target_id == agent_id
            )
            or (trigger.target_type == TriggerTarget.GOAL and trigger.target_id in goal_ids)
        ]
    return [trigger_view(trigger) for trigger in triggers]


def _next_after(trigger: Trigger, after: datetime | None = None) -> str | None:
    if trigger.kind != TriggerKind.SCHEDULE:
        return None
    return schedule_mod.next_fire_iso(trigger.schedule, after)


def create_trigger(agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    agent_service.get_agent(agent_id)
    target_type = str(payload.get("target_type") or "agent")
    target_id = str(payload.get("target_id") or agent_id)
    if target_type == "goal":
        goal = work_store.get_goal(target_id)
        if goal is None:
            raise ValueError(f"Goal not found: {target_id}")
        if goal.agent_id != agent_id:
            raise ValueError("That goal belongs to another agent")
    else:
        target_type = "agent"
        target_id = agent_id
    try:
        kind = TriggerKind(str(payload.get("kind") or "schedule"))
    except ValueError as exc:
        raise ValueError(f"Unknown trigger kind: {payload.get('kind')}") from exc
    schedule = str(payload.get("schedule") or "")
    if kind == TriggerKind.SCHEDULE:
        if not schedule:
            raise ValueError("A scheduled trigger needs a schedule")
        if schedule_mod.next_fire(schedule, datetime.now(UTC)) is None:
            raise ValueError("Schedule must be a cron expression, interval or future ISO timestamp")
    trigger = trigger_store.new_trigger(
        target_type,
        target_id,
        kind=kind,
        schedule=schedule,
        template=str(payload.get("template") or ""),
        filter=dict(payload.get("filter") or {}),
        enabled=bool(payload.get("enabled", True)),
        quiet_hours=dict(payload.get("quiet_hours") or {}),
        missed_run_policy=str(payload.get("missed_run_policy") or "skip"),
    )
    trigger.next_fire_at = _next_after(trigger)
    trigger_store.create_trigger(trigger)
    if trigger.target_type == TriggerTarget.GOAL:
        goal = work_store.get_goal(trigger.target_id)
        if goal is not None:
            goal.trigger_id = trigger.id
            goal.next_review_at = trigger.next_fire_at
            work_store.update_goal(goal)
    _publish(ev.TRIGGER_CREATED, trigger_view(trigger))
    return trigger_view(trigger)


def update_trigger(trigger_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    trigger = trigger_store.require_trigger(trigger_id)
    if "template" in payload:
        trigger.template = str(payload.get("template") or "")
    if "schedule" in payload:
        trigger.schedule = str(payload.get("schedule") or "")
    if "enabled" in payload:
        trigger.enabled = bool(payload.get("enabled"))
    if "quiet_hours" in payload:
        trigger.quiet_hours = dict(payload.get("quiet_hours") or {})
    if "missed_run_policy" in payload:
        trigger.missed_run_policy = str(payload.get("missed_run_policy") or "skip")
    if "filter" in payload:
        trigger.filter = dict(payload.get("filter") or {})
    if "kind" in payload:
        try:
            trigger.kind = TriggerKind(str(payload.get("kind")))
        except ValueError:
            pass
    trigger.next_fire_at = _next_after(trigger) if trigger.enabled else None
    trigger_store.update_trigger(trigger)
    if trigger.target_type == TriggerTarget.GOAL:
        goal = work_store.get_goal(trigger.target_id)
        if goal is not None:
            goal.trigger_id = trigger.id if trigger.enabled else ""
            goal.next_review_at = trigger.next_fire_at
            work_store.update_goal(goal)
    _publish(ev.TRIGGER_CREATED, trigger_view(trigger))
    return trigger_view(trigger)


def set_enabled(trigger_id: str, enabled: bool) -> dict[str, Any]:
    trigger = trigger_store.require_trigger(trigger_id)
    trigger.enabled = bool(enabled)
    trigger.next_fire_at = _next_after(trigger) if enabled else None
    trigger_store.update_trigger(trigger)
    if trigger.target_type == TriggerTarget.GOAL:
        goal = work_store.get_goal(trigger.target_id)
        if goal is not None:
            goal.next_review_at = trigger.next_fire_at
            work_store.update_goal(goal)
    _publish(ev.TRIGGER_CREATED, trigger_view(trigger))
    return trigger_view(trigger)


def delete_trigger(trigger_id: str) -> dict[str, Any]:
    trigger = trigger_store.require_trigger(trigger_id)
    trigger_store.delete_trigger(trigger_id)
    if trigger.target_type == TriggerTarget.GOAL:
        goal = work_store.get_goal(trigger.target_id)
        if goal is not None:
            goal.trigger_id = ""
            goal.next_review_at = None
            work_store.update_goal(goal)
    _publish(ev.TRIGGER_CREATED, {"trigger_id": trigger_id, "deleted": True})
    return {"deleted": True, "trigger_id": trigger_id}


def history(trigger_id: str, limit: int = 50) -> dict[str, Any]:
    trigger_store.require_trigger(trigger_id)
    return {"trigger_id": trigger_id, "fires": trigger_store.fire_history(trigger_id, limit=limit)}


def _in_quiet_hours(quiet_hours: dict[str, Any], now: datetime) -> bool:
    start = str(quiet_hours.get("start") or "").strip()
    end = str(quiet_hours.get("end") or "").strip()
    if not start or not end:
        return False
    try:
        tz: tzinfo = ZoneInfo(str(quiet_hours.get("tz") or "UTC"))
    except Exception:  # noqa: BLE001
        tz = UTC
    local = now.astimezone(tz)
    try:
        start_h, start_m = [int(part) for part in start.split(":")[:2]]
        end_h, end_m = [int(part) for part in end.split(":")[:2]]
    except (ValueError, IndexError):
        return False
    current = local.hour * 60 + local.minute
    start_mins = start_h * 60 + start_m
    end_mins = end_h * 60 + end_m
    if start_mins <= end_mins:
        return start_mins <= current < end_mins
    return current >= start_mins or current < end_mins


def _agent_can_run(agent: Agent) -> tuple[bool, str]:
    active = run_store.list_runs(agent_id=agent.id, status="running,waiting", limit=1)
    if active:
        return False, "agent is already running"
    budget = usage_service.run_start_check(agent)
    if budget.get("decision") == "block":
        return False, str(budget.get("reason") or "budget exhausted")
    return True, ""


def fire(
    trigger: Trigger,
    *,
    scheduled_for: str = "",
    engine: Any | None = None,
    force: bool = False,
    origin: str = "schedule",
    source: str = "",
) -> dict[str, Any] | None:
    now = datetime.now(UTC)
    scheduled_for = scheduled_for or _iso(now)
    source = str(source or "").strip().lower()
    if not source and origin in ("manual", "webhook"):
        source = "test" if origin == "manual" else "webhook"
    priority = str(trigger.filter.get("priority") or "").lower()
    if _in_quiet_hours(trigger.quiet_hours, now) and priority != "high":
        trigger_store.record_fire(
            trigger.id,
            scheduled_for,
            status="skipped",
            detail="quiet hours",
            source=source,
        )
        trigger.next_fire_at = _next_after(trigger, now)
        trigger_store.update_trigger(trigger)
        _publish(
            TRIGGER_SKIPPED,
            {"trigger_id": trigger.id, "scheduled_for": scheduled_for, "reason": "quiet_hours"},
        )
        return None
    if not force and trigger_store.has_fire(trigger.id, scheduled_for):
        return None
    agent = _target_agent(trigger)
    if agent is None:
        _publish(
            ev.TRIGGER_FAILED,
            {"trigger_id": trigger.id, "error": "target agent is missing"},
        )
        return None
    goal = _target_goal(trigger)
    title = (trigger.template or "").strip().splitlines()[0] if trigger.template else ""
    title = title or (goal.title if goal is not None else f"Scheduled work for {agent.label}")
    title = title[:120]
    brief = trigger.template.strip() if trigger.template else title
    metadata = {
        "trigger_id": trigger.id,
        "trigger_origin": origin,
        "trigger_source": source,
        "scheduled_for": scheduled_for,
        "priority": priority,
        "auto_run": bool(trigger.filter.get("auto_run", True)),
    }
    try:
        from palimind.agent_os.services import waits as wait_service

        woken = wait_service.wake(agent.id, routine_id=trigger.id)
    except Exception:  # noqa: BLE001 - waits are optional
        woken = []
    if woken:
        metadata["woken_waits"] = [item["id"] for item in woken]
        notes = "\n".join(
            f"- {item['id']}: {str(item.get('note') or '').strip()[:400]}" for item in woken
        )
        brief = f"{brief}\n\n[Woken waits]\n{notes}"
    try:
        task = work_service.create_task(
            agent.id,
            {
                "title": title,
                "brief": brief,
                "goal_id": goal.id if goal is not None else "",
                "origin": "trigger",
                "priority": 1 if priority == "high" else 0,
                "status": TaskStatus.QUEUED.value,
                "metadata": metadata,
            },
        )
    except Exception as exc:  # noqa: BLE001
        trigger_store.record_fire(
            trigger.id,
            scheduled_for,
            status="failed",
            detail=str(exc),
            source=source,
        )
        _publish(ev.TRIGGER_FAILED, {"trigger_id": trigger.id, "error": str(exc)})
        return None

    trigger_store.record_fire(
        trigger.id,
        scheduled_for,
        task_id=task["id"],
        status="fired",
        detail=origin,
        source=source,
    )
    trigger.last_fire_at = utc_now()
    trigger.next_fire_at = _next_after(trigger, now)
    trigger_store.update_trigger(trigger)
    if goal is not None:
        goal.next_review_at = trigger.next_fire_at
        work_store.update_goal(goal)

    _publish(
        ev.TRIGGER_FIRED,
        {
            "trigger_id": trigger.id,
            "task_id": task["id"],
            "agent_id": agent.id,
            "goal_id": goal.id if goal is not None else "",
            "scheduled_for": scheduled_for,
            "origin": origin,
        },
    )

    auto_run = bool(trigger.filter.get("auto_run", True))
    if auto_run:
        can_run, reason = _agent_can_run(agent)
        if can_run:
            try:
                work_service.run_task(task["id"], engine=_engine(engine))
            except Exception as exc:  # noqa: BLE001
                _publish(
                    ev.SYSTEM_WARNING,
                    {"agent_id": agent.id, "code": "trigger_run_failed", "message": str(exc)},
                )
        else:
            _publish(
                ev.SYSTEM_WARNING,
                {
                    "agent_id": agent.id,
                    "code": "trigger_deferred",
                    "message": f"Task queued: {reason}",
                },
            )
    return task


def run_now(
    trigger_id: str,
    *,
    engine: Any | None = None,
    source: str = "test",
) -> dict[str, Any] | None:
    trigger = trigger_store.require_trigger(trigger_id)
    return fire(
        trigger,
        scheduled_for=_iso(datetime.now(UTC)),
        engine=engine,
        force=True,
        origin="manual",
        source=source,
    )


def tick(now: datetime | None = None, *, engine: Any | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    due = trigger_store.due_triggers(_iso(now), limit=200)
    fired: list[dict[str, Any]] = []
    for trigger in due:
        scheduled = _parse_dt(trigger.next_fire_at)
        if scheduled is None:
            trigger.next_fire_at = _next_after(trigger, now)
            trigger_store.update_trigger(trigger)
            continue
        late = max(0.0, (now - scheduled).total_seconds())
        grace = float(trigger.filter.get("grace_seconds") or 300)
        if late > grace and trigger.missed_run_policy == "skip":
            trigger_store.record_fire(
                trigger.id,
                trigger.next_fire_at or _iso(now),
                status="skipped",
                detail="missed",
            )
            trigger.next_fire_at = _next_after(trigger, now)
            trigger_store.update_trigger(trigger)
            _publish(
                TRIGGER_SKIPPED,
                {
                    "trigger_id": trigger.id,
                    "scheduled_for": trigger.next_fire_at,
                    "reason": "missed",
                },
            )
            continue
        if late > grace and trigger.missed_run_policy == "catch_up":
            trigger_store.record_fire(
                trigger.id,
                trigger.next_fire_at or _iso(now),
                status="skipped",
                detail="catch_up_bounded",
            )
            scheduled_for = _iso(now)
        else:
            scheduled_for = trigger.next_fire_at or _iso(now)
        task = fire(trigger, scheduled_for=scheduled_for, engine=engine, origin="schedule")
        if task is not None:
            fired.append(task)
    tick_watchers(now, engine=engine)
    _pump_queued(engine=engine)
    return fired


def _pump_queued(*, engine: Any | None = None) -> None:
    """Start queued trigger tasks when their agent has capacity."""
    queued = work_store.list_tasks(status=TaskStatus.QUEUED.value, limit=100)[0]
    started_agents: set[str] = set()
    for task in queued:
        if task.agent_id in started_agents:
            continue
        if task.status is not TaskStatus.QUEUED:
            continue
        if not bool(task.metadata.get("auto_run", True)):
            continue
        if task.group_id:
            group = group_store.get_group(task.group_id)
            if group is not None and str(group.status or "active") != "active":
                continue
        agent = agent_store.get_agent(task.agent_id)
        if agent is None:
            continue
        can_run, _reason = _agent_can_run(agent)
        if not can_run:
            continue
        try:
            work_service.run_task(task.id, engine=_engine(engine))
            started_agents.add(task.agent_id)
        except Exception:  # noqa: BLE001 - a queued task can retry next tick
            continue


def tick_watchers(now: datetime | None = None, *, engine: Any | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(UTC)
    fired: list[dict[str, Any]] = []
    for trigger in trigger_store.list_triggers(kind=TriggerKind.WATCHER.value, enabled=True, limit=100):
        last = _watcher_last_scan.get(trigger.id, 0.0)
        if now.timestamp() - last < 30:
            continue
        _watcher_last_scan[trigger.id] = now.timestamp()
        raw_path = str(trigger.filter.get("path") or "").strip()
        if not raw_path:
            continue
        root = Path(raw_path).expanduser()
        if not root.exists():
            continue
        snapshot: dict[str, float] = {}
        files = [root] if root.is_file() else list(root.rglob("*"))
        for path in files[:2000]:
            if not path.is_file():
                continue
            if any(part in _IGNORED_WATCH_PARTS for part in path.parts):
                continue
            if path.suffix in (".tmp", ".swp", ".pyc"):
                continue
            try:
                snapshot[str(path)] = path.stat().st_mtime
            except OSError:
                continue
        previous = _watcher_state.get(trigger.id)
        _watcher_state[trigger.id] = snapshot
        if previous is None:
            continue
        changed = [
            path for path, mtime in snapshot.items() if previous.get(path) != mtime
        ]
        if not changed:
            continue
        changed.sort()
        marker = f"watch:{int(max(snapshot[path] for path in changed))}:{changed[0]}"
        task = fire(trigger, scheduled_for=marker, engine=engine, origin="watcher")
        if task is not None:
            fired.append(task)
    return fired


def fire_event(
    event_type: str,
    payload: dict[str, Any] | None = None,
    *,
    event_id: str = "",
    engine: Any | None = None,
) -> list[dict[str, Any]]:
    fired: list[dict[str, Any]] = []
    for trigger in trigger_store.list_triggers(kind=TriggerKind.EVENT.value, enabled=True, limit=100):
        wanted = str(trigger.filter.get("event_type") or "*")
        if wanted not in ("*", event_type):
            continue
        marker = f"event:{event_id or hashlib.sha256(str(payload or {}).encode()).hexdigest()[:24]}"
        task = fire(trigger, scheduled_for=marker, engine=engine, origin="event")
        if task is not None:
            fired.append(task)
    return fired


def handle_webhook(
    trigger_id: str,
    body: bytes,
    *,
    signature: str = "",
    delivery_id: str = "",
    engine: Any | None = None,
) -> tuple[int, dict[str, Any]]:
    trigger = trigger_store.require_trigger(trigger_id)
    if trigger.kind != TriggerKind.WEBHOOK:
        return 400, {"error": "Trigger is not a webhook"}
    secret = str(trigger.filter.get("secret") or os.environ.get("PALIMIND_WEBHOOK_SECRET") or "")
    if secret:
        expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        provided = signature.replace("sha256=", "").strip()
        if not provided or not hmac.compare_digest(expected, provided):
            return 401, {"error": "Invalid signature"}
    marker = delivery_id or hashlib.sha256(body).hexdigest()[:32]
    from palimind.agent_os.store import routines as routine_store

    existing = routine_store.get_webhook_receipt(trigger.id, marker)
    if existing is not None or trigger_store.has_fire(trigger.id, f"webhook:{marker}"):
        return 200, {"status": "duplicate", "receipt": existing}
    task = fire(
        trigger,
        scheduled_for=f"webhook:{marker}",
        engine=engine,
        origin="webhook",
        force=True,
    )
    status = "fired" if task else "ignored"
    routine_store.record_webhook_receipt(
        trigger.id,
        marker,
        status=status,
        task_id=str((task or {}).get("id") or ""),
    )
    return (202 if task else 200), {"status": status, "task": task, "receipt_id": marker}


def tick_once(engine: Any | None = None) -> list[dict[str, Any]]:
    return tick(engine=engine)


def reset_for_tests() -> None:
    _watcher_state.clear()
    _watcher_last_scan.clear()


__all__ = [
    "TRIGGER_SKIPPED",
    "create_trigger",
    "delete_trigger",
    "fire",
    "fire_event",
    "handle_webhook",
    "history",
    "list_triggers",
    "reset_for_tests",
    "run_now",
    "set_enabled",
    "set_engine_factory",
    "tick",
    "tick_watchers",
    "trigger_view",
    "update_trigger",
]
