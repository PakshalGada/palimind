"""Routines and handoff flows for Agent OS v2.

A routine is a v2 trigger with routine metadata.  Run history comes from the
trigger fire log, enriched with task/run results.  Flow links create a
downstream task for another agent after a routine run completes.
"""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain.errors import ValidationError
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import triggers as trigger_service
from palimind.agent_os.services import work as work_service
from palimind.agent_os.store import routines as routine_store
from palimind.agent_os.store import triggers as trigger_store

MAX_FLOW_DEPTH = 3


def create_routine(agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    agent_service.get_agent(agent_id)
    work = dict(payload)
    filter_data = dict(work.get("filter") or {})
    filter_data["routine"] = True
    if payload.get("name"):
        filter_data["routine_name"] = str(payload["name"])
    work["filter"] = filter_data
    work.setdefault("kind", "schedule")
    return trigger_service.create_trigger(agent_id, work)


def list_routines(agent_id: str = "") -> list[dict[str, Any]]:
    return trigger_service.list_triggers(agent_id)


def get_routine(routine_id: str) -> dict[str, Any]:
    return trigger_store.require_trigger(routine_id)


def update_routine(routine_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    return trigger_service.update_trigger(routine_id, payload)


def delete_routine(routine_id: str) -> dict[str, Any]:
    return trigger_service.delete_trigger(routine_id)


def run_now(routine_id: str) -> dict[str, Any] | None:
    return trigger_service.run_now(routine_id)


def set_paused(routine_id: str, paused: bool) -> dict[str, Any]:
    return trigger_service.set_enabled(routine_id, not paused)


def run_history(routine_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    trigger_store.require_trigger(routine_id)
    out: list[dict[str, Any]] = []
    for fire in trigger_store.fire_history(routine_id, limit=limit):
        item = dict(fire)
        task_id = str(item.get("task_id") or "")
        if task_id:
            try:
                task = work_service.get_task(task_id)
                item["task_status"] = task.get("status")
                item["task_title"] = task.get("title")
                latest = task.get("latest_run") or {}
                item["answer"] = latest.get("output") or ""
                item["error"] = latest.get("error") or task.get("error") or ""
            except Exception:  # noqa: BLE001 - history survives a deleted task
                pass
        out.append(item)
    return out


def list_flows(routine_id: str) -> list[dict[str, Any]]:
    trigger_store.require_trigger(routine_id)
    return routine_store.list_links(routine_id)


def add_flow(routine_id: str, target_agent_id: str) -> dict[str, Any]:
    trigger = trigger_store.require_trigger(routine_id)
    target = agent_service.get_agent(str(target_agent_id))
    if str(target.id) == str(trigger.target_id):
        raise ValidationError("a routine cannot hand off to its own agent")
    link = routine_store.add_link(routine_id, target.id)
    _publish(ev.WORK_CHANGED, {"scope": "routine", "id": routine_id})
    return link


def remove_flow(routine_id: str, target_agent_id: str) -> dict[str, Any]:
    return {
        "removed": routine_store.remove_link(routine_id, target_agent_id),
        "routine_id": routine_id,
        "target_agent_id": target_agent_id,
    }


def on_task_finalized(task: Any, run: Any) -> None:
    routine_id = str(task.metadata.get("trigger_id") or "")
    if not routine_id:
        return
    depth = int(task.metadata.get("flow_depth") or 0)
    if depth >= MAX_FLOW_DEPTH:
        return
    output = str(getattr(run, "output", "") or "").strip()
    for link in routine_store.list_links(routine_id):
        target_agent_id = str(link.get("target_agent_id") or "")
        if not target_agent_id:
            continue
        try:
            agent_service.get_agent(target_agent_id)
        except Exception:  # noqa: BLE001 - a deleted target stops that link
            continue
        work_service.create_task(
            target_agent_id,
            {
                "title": f"Handoff: {task.title}"[:120],
                "brief": (
                    f"Routine handoff from {task.title}.\n\n"
                    f"Result:\n{output or '(no output)'}"
                ),
                "origin": "trigger",
                "status": "queued",
                "metadata": {
                    "flow_from": task.id,
                    "flow_depth": depth + 1,
                    "flow_routine_id": routine_id,
                    "auto_run": True,
                },
            },
        )


def _publish(event_type: str, data: dict[str, Any]) -> None:
    try:
        ev.publish_sync(event_type, data)
    except Exception:  # noqa: BLE001
        pass


__all__ = [
    "MAX_FLOW_DEPTH",
    "add_flow",
    "create_routine",
    "delete_routine",
    "get_routine",
    "list_flows",
    "list_routines",
    "on_task_finalized",
    "remove_flow",
    "run_history",
    "run_now",
    "set_paused",
    "update_routine",
]
