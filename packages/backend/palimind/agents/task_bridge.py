"""Keep a board task and its agent execution lane in sync.

A board task is the user-facing work item: title, prompt, priority, status and
result. An agent task lane is the execution thread that owns the queue item,
mailbox deliveries and per-agent concurrency. The bridge makes the lane's
terminal state visible on the board without exposing the second model in the
UI.
"""

from __future__ import annotations

import time
from typing import Any

_MIGRATION_DONE = False

_BOARD_STATUS = {
    "open": "todo",
    "running": "in_progress",
    "completed": "completed",
    "failed": "failed",
    "cancelled": "todo",
    "closed": "completed",
}


def board_status_for(lane_status: str, current: str = "") -> str:
    """Map a lane status onto the board status, preserving a manual column move."""
    mapped = _BOARD_STATUS.get(str(lane_status or ""), "")
    if not mapped:
        return current
    # A user who moved the card to "pending_approval" keeps that column until
    # the lane reaches a terminal state.
    if current == "pending_approval" and lane_status in {"open", "running"}:
        return current
    return mapped


def sync_lane_to_board(lane: dict[str, Any]) -> dict[str, Any] | None:
    """Mirror one lane's status/result onto its linked board task."""
    board_task_id = str(lane.get("board_task_id") or "")
    if not board_task_id:
        return None
    from palimind.storage import task_store as board_store

    board_task = board_store.get_task(board_task_id)
    if board_task is None:
        return None

    lane_status = str(lane.get("status") or "")
    current_board_status = str(board_task.get("status") or "todo")
    changes: dict[str, Any] = {
        "_actor": "agent",
        "status": board_status_for(lane_status, current_board_status),
    }

    result = str(lane.get("result") or "")
    error = str(lane.get("error") or "")
    if result:
        changes["output"] = result
    metadata = dict(board_task.get("metadata") or {})
    metadata["lane_id"] = str(lane.get("id") or "")
    metadata["lane_status"] = lane_status
    if error:
        metadata["lane_error"] = error
    changes["metadata"] = metadata

    if lane_status == "running" and not board_task.get("started_at"):
        changes["started_at"] = time.time()
    if lane_status in {"completed", "failed", "cancelled", "closed"}:
        changes["completed_at"] = board_task.get("completed_at") or time.time()
        started = board_task.get("started_at")
        if started:
            changes["duration"] = max(0.0, float(changes["completed_at"]) - float(started))

    if changes["status"] == current_board_status and not result and not error:
        return board_task
    return board_store.update_task(board_task_id, changes)


def migrate_unlinked_lanes() -> int:
    """Give pre-existing agent task lanes a board task, once per process.

    The task board used to have its own store while per-agent task lanes lived
    only in the Agents rail. New work links the two; this backfill keeps old
    lanes visible in the single Tasks surface.
    """
    global _MIGRATION_DONE
    if _MIGRATION_DONE:
        return 0
    _MIGRATION_DONE = True

    from palimind.agents import tasks
    from palimind.storage import task_store as board_store

    existing = {
        str((item.get("metadata") or {}).get("lane_id") or "")
        for item in board_store.list_tasks()
    }
    created = 0
    for lane in tasks.list_tasks(agent_id="", include_closed=True, limit=500):
        lane_id = str(lane.get("id") or "")
        if not lane_id or lane.get("board_task_id") or lane_id in existing:
            continue
        title = str(lane.get("title") or "Task")
        metadata = {
            "lane_id": lane_id,
            "lane_status": str(lane.get("status") or ""),
            "migrated_from_lane": True,
        }
        board_task = board_store.create_task(
            {
                "agent_id": str(lane.get("agent_id") or ""),
                "title": title,
                "description": str(lane.get("input") or ""),
                "prompt": str(lane.get("input") or title),
                "status": board_status_for(str(lane.get("status") or "")),
                "priority": "medium",
                "output": str(lane.get("result") or ""),
                "metadata": metadata,
                "created_at": lane.get("created_at") or time.time(),
                "started_at": lane.get("created_at"),
                "completed_at": lane.get("closed_at"),
            }
        )
        tasks.link_board_task(lane_id, str(board_task.get("id") or ""))
        created += 1
    return created
