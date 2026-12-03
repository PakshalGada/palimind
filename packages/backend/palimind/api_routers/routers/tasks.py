"""Task board endpoints.

Board tasks are the user-facing work item. Running one creates or reuses an
agent task lane, queues it through the normal agent queue, and mirrors the
lane's status back onto the board. The endpoint returns immediately; clients
follow progress through the task detail endpoint or the global event stream.
"""

from __future__ import annotations

import asyncio
import time

from fastapi import APIRouter, Request

from palimind.agents import tasks
from palimind.agents.events import publish_agents_changed
from palimind.agents.registry import get_registry
from palimind.agents.task_bridge import migrate_unlinked_lanes
from palimind.storage import task_store as board_store

router = APIRouter(prefix="/api/tasks", tags=["tasks"])

_ACTIVE_LANE_STATUSES = {"open", "running"}


def _task_with_lane(task: dict) -> dict:
    metadata = dict(task.get("metadata") or {})
    lane_id = str(metadata.get("lane_id") or "")
    lane = tasks.get_task(lane_id) if lane_id else None
    return {**task, "lane": lane}


@router.get("")
async def get_tasks():
    await asyncio.to_thread(migrate_unlinked_lanes)
    items = await asyncio.to_thread(board_store.list_tasks)
    return {"tasks": items}


@router.get("/{task_id}")
async def get_task(task_id: str):
    task = await asyncio.to_thread(board_store.get_task, task_id)
    if task is None:
        return {"error": "Task not found"}
    return {"task": await asyncio.to_thread(_task_with_lane, task)}


@router.post("")
async def create_task_endpoint(req: Request):
    try:
        data = await req.json()
    except Exception:
        return {"error": "Invalid JSON body"}
    task = await asyncio.to_thread(board_store.create_task, data)
    await publish_agents_changed("task_created", task_id=str(task.get("id") or ""))
    return {"task": task}


@router.patch("/{task_id}")
async def update_task_endpoint(task_id: str, req: Request):
    try:
        changes = await req.json()
    except Exception:
        return {"error": "Invalid JSON body"}
    task = await asyncio.to_thread(board_store.update_task, task_id, changes)
    if task is not None:
        await publish_agents_changed("task_updated", task_id=task_id)
    return {"task": task} if task is not None else {"error": "Task not found"}


@router.delete("/{task_id}")
async def delete_task_endpoint(task_id: str):
    ok = await asyncio.to_thread(board_store.delete_task, task_id)
    return {"status": "success" if ok else "not_found"}


@router.post("/{task_id}/run")
async def run_task_endpoint(task_id: str, req: Request):
    """Start (or resume) the agent lane for a board task and return at once."""
    task = await asyncio.to_thread(board_store.get_task, task_id)
    if task is None:
        return {"error": "Task not found"}
    agent_id = str(task.get("agent_id") or "")
    if not agent_id:
        return {"error": "Task has no agent assigned"}
    defn = await asyncio.to_thread(get_registry().get_by_id, agent_id)
    if defn is None:
        return {"error": "Assigned agent not found"}

    try:
        body = await req.json()
    except Exception:
        body = {}
    prompt = str(
        (body or {}).get("input")
        or task.get("prompt")
        or task.get("description")
        or task.get("title")
        or "Run your task."
    )

    metadata = dict(task.get("metadata") or {})
    lane_id = str(metadata.get("lane_id") or "")
    lane = await asyncio.to_thread(tasks.get_task, lane_id) if lane_id else None
    if lane is not None and str(lane.get("status") or "") in _ACTIVE_LANE_STATUSES:
        return {"status": "already_running", "task": _task_with_lane(task), "lane": lane}

    if lane is None:
        lane = await asyncio.to_thread(
            tasks.create_task,
            agent_id,
            str(task.get("title") or "Task"),
            input_text=prompt,
            priority=int(task.get("metadata", {}).get("priority") or 0),
            board_task_id=task_id,
        )

    # Mark running before enqueue so a fast worker cannot finish first and then
    # be regressed to "running" by this request.
    await asyncio.to_thread(tasks.mark_running, lane["id"])

    # Queue the lane. This also records the mailbox delivery and durable job.
    from palimind.agents.tasks_api import _queue_task

    queued = await asyncio.to_thread(_queue_task, agent_id, lane, prompt)
    if queued and queued.get("error"):
        await asyncio.to_thread(tasks.fail_task, lane["id"], str(queued["error"]))
        return {"error": str(queued["error"]), "task": _task_with_lane(task)}

    metadata["lane_id"] = str(lane["id"])
    metadata["lane_status"] = "running"
    started = time.time()
    updated = await asyncio.to_thread(
        board_store.update_task,
        task_id,
        {
            "status": "in_progress",
            "started_at": task.get("started_at") or started,
            "metadata": metadata,
            "_actor": "user",
        },
    )
    await publish_agents_changed("task_started", task_id=task_id, lane_id=str(lane["id"]))
    return {
        "status": "started",
        "task": _task_with_lane(updated or task),
        "lane": await asyncio.to_thread(tasks.get_task, lane["id"]),
        "queued": queued,
    }


@router.post("/{task_id}/stop")
async def stop_task_endpoint(task_id: str):
    task = await asyncio.to_thread(board_store.get_task, task_id)
    if task is None:
        return {"error": "Task not found"}
    metadata = dict(task.get("metadata") or {})
    lane_id = str(metadata.get("lane_id") or "")
    if lane_id:
        await asyncio.to_thread(tasks.stop_task, lane_id)
    metadata["lane_status"] = "cancelled"
    updated = await asyncio.to_thread(
        board_store.update_task,
        task_id,
        {"status": "todo", "metadata": metadata, "_actor": "user"},
    )
    await publish_agents_changed("task_stopped", task_id=task_id)
    return {"task": _task_with_lane(updated or task)}


@router.get("/{task_id}/lane")
async def get_task_lane(task_id: str):
    task = await asyncio.to_thread(board_store.get_task, task_id)
    if task is None:
        return {"error": "Task not found"}
    metadata = dict(task.get("metadata") or {})
    lane_id = str(metadata.get("lane_id") or "")
    if not lane_id:
        return {"lane": None, "deliveries": []}
    lane = await asyncio.to_thread(tasks.get_task, lane_id)
    deliveries = []
    if lane is not None:
        try:
            from palimind.agents import mailbox

            deliveries = await asyncio.to_thread(
                mailbox.list_deliveries,
                lane.get("agent_id") or "",
                task_id=lane_id,
                limit=50,
            )
        except Exception:
            deliveries = []
    return {"lane": lane, "deliveries": deliveries}
