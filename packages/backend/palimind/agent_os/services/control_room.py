"""Control Room read model: what needs you, what is running, what is next."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from palimind.agent_os.domain.models import TriggerTarget
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import read_models
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import reviews as review_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import triggers as trigger_store
from palimind.agent_os.store import work as work_store


def _epoch(iso_value: str | None) -> float | None:
    if not iso_value:
        return None
    try:
        return datetime.fromisoformat(iso_value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _upcoming_view(trigger: Any) -> dict[str, Any]:
    agent = None
    goal = None
    if trigger.target_type == TriggerTarget.AGENT:
        agent = agent_store.get_agent(trigger.target_id)
    elif trigger.target_type == TriggerTarget.GOAL:
        goal = work_store.get_goal(trigger.target_id)
        if goal is not None:
            agent = agent_store.get_agent(goal.agent_id)
    label = trigger.template or (goal.title if goal is not None else "") or trigger.schedule
    return {
        "trigger_id": trigger.id,
        "target_type": trigger.target_type.value,
        "target_id": trigger.target_id,
        "agent": read_models.agent_ref(agent),
        "kind": trigger.kind.value,
        "schedule": trigger.schedule,
        "template": trigger.template,
        "next_fire_at": trigger.next_fire_at,
        "next_fire_epoch": _epoch(trigger.next_fire_at),
        "label": label[:120],
    }


def _budget_used() -> float:
    today = datetime.now(UTC).date().isoformat()
    used = 0.0
    for run in run_store.list_runs(limit=200):
        if str(run.created_at or "").startswith(today):
            try:
                used += float((run.usage or {}).get("cost") or 0)
            except (TypeError, ValueError):
                continue
    return round(used, 4)


def control_room() -> dict[str, Any]:
    agents = agent_service.list_agents()
    pending = [
        read_models.review_view(review)
        for review in review_store.pending_reviews(limit=50)
    ]
    working_runs = run_store.list_runs(status="running", limit=50) + run_store.list_runs(
        status="waiting", limit=50
    )
    working_runs.sort(key=lambda run: run.started_at or run.created_at)
    working = [read_models.working_view(run) for run in working_runs]
    outcomes = [
        read_models.outcome_view(run)
        for run in run_store.list_runs(status="completed", limit=20)
    ]
    seen = {item["run_id"] for item in outcomes}
    for task in work_store.list_tasks(status="review", limit=20)[0]:
        task_runs = run_store.list_runs(agent_id=task.agent_id, task_id=task.id, limit=1)
        if task_runs and task_runs[0].id not in seen:
            seen.add(task_runs[0].id)
            outcomes.append(read_models.outcome_view(task_runs[0]))
    outcomes.sort(key=lambda item: str(item.get("finished_at") or ""), reverse=True)
    upcoming = [_upcoming_view(trigger) for trigger in trigger_store.list_upcoming(limit=20)]
    return {
        "counts": {
            "agents": len(agents),
            "working": len(working),
            "needs_you": len(pending),
            "scheduled": len(upcoming),
            "budget_used": _budget_used(),
        },
        "needs_you": pending,
        "working": working,
        "upcoming": upcoming,
        "outcomes": outcomes,
        "agents": agents,
    }


def inbox() -> dict[str, Any]:
    return {
        "reviews": [
            read_models.review_view(review)
            for review in review_store.pending_reviews(limit=100)
        ]
    }


__all__ = ["control_room", "inbox"]
