"""Versioned Agent OS events.

The event envelope is deliberately small::

    {"id": "evt_...", "type": "run.completed", "ts": 1760000000.0, "data": {...}}

Persistence and replay are delegated to the existing event hub so the v2 feed
has the same durability and reconnect semantics as the rest of PaliMind.
High-frequency token deltas are published without persistence; everything the
UI needs to rebuild state after a reconnect is persisted.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

STREAM = "agent_os"

# ── event names ──────────────────────────────────────────────────────────

AGENT_CREATED = "agent.created"
AGENT_UPDATED = "agent.updated"
AGENT_ARCHIVED = "agent.archived"
AGENT_STATUS = "agent.status"

GOAL_CREATED = "goal.created"
GOAL_UPDATED = "goal.updated"
GOAL_COMPLETED = "goal.completed"

TASK_CREATED = "task.created"
TASK_UPDATED = "task.updated"
TASK_ASSIGNED = "task.assigned"

RUN_STARTED = "run.started"
RUN_STEP = "run.step"
RUN_TOOL = "run.tool"
RUN_USAGE = "run.usage"
RUN_COMPLETED = "run.completed"
RUN_FAILED = "run.failed"

MESSAGE_DELTA = "message.delta"
MESSAGE_CREATED = "message.created"
MESSAGE_REACTED = "message.reacted"

REVIEW_CREATED = "review.created"
REVIEW_RESOLVED = "review.resolved"

TRIGGER_CREATED = "trigger.created"
TRIGGER_FIRED = "trigger.fired"
TRIGGER_FAILED = "trigger.failed"

APPROVAL_REQUESTED = "approval.requested"
APPROVAL_RESOLVED = "approval.resolved"
QUESTION_ASKED = "question.asked"
QUESTION_ANSWERED = "question.answered"

DESK_FRAME = "desk.frame"
DESK_ACTION = "desk.action"
DESK_TAKEOVER = "desk.takeover"

GROUP_MESSAGE = "group.message"
GROUP_TASK = "group.task"
WORK_CHANGED = "work.changed"
SYSTEM_WARNING = "system.warning"

EVENT_TYPES = frozenset(
    {
        AGENT_CREATED,
        AGENT_UPDATED,
        AGENT_ARCHIVED,
        AGENT_STATUS,
        GOAL_CREATED,
        GOAL_UPDATED,
        GOAL_COMPLETED,
        TASK_CREATED,
        TASK_UPDATED,
        TASK_ASSIGNED,
        RUN_STARTED,
        RUN_STEP,
        RUN_TOOL,
        RUN_USAGE,
        RUN_COMPLETED,
        RUN_FAILED,
        MESSAGE_DELTA,
        MESSAGE_CREATED,
        MESSAGE_REACTED,
        REVIEW_CREATED,
        REVIEW_RESOLVED,
        TRIGGER_CREATED,
        TRIGGER_FIRED,
        TRIGGER_FAILED,
        APPROVAL_REQUESTED,
        APPROVAL_RESOLVED,
        QUESTION_ASKED,
        QUESTION_ANSWERED,
        DESK_FRAME,
        DESK_ACTION,
        DESK_TAKEOVER,
        GROUP_MESSAGE,
        GROUP_TASK,
        WORK_CHANGED,
        SYSTEM_WARNING,
    }
)


def envelope(event_type: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "type": str(event_type),
        "ts": time.time(),
        "data": dict(data or {}),
    }


async def publish(
    event_type: str,
    data: dict[str, Any] | None = None,
    *,
    persist: bool = True,
) -> dict[str, Any]:
    """Publish one event on the Agent OS stream.

    Token deltas pass ``persist=False``; they reach live subscribers but do
    not write one SQLite row per token.  All state-changing events persist.
    """
    from palimind.events.hub import hub

    return await hub.publish(STREAM, envelope(event_type, data), persist=persist)


def publish_sync(
    event_type: str,
    data: dict[str, Any] | None = None,
    *,
    persist: bool = True,
) -> dict[str, Any]:
    """Publish from synchronous code with a running loop, or persist only.

    Store code sometimes runs in a worker thread.  If no loop is available we
    write the persisted event directly; live fan-out is a UI concern and the
    next SSE connection replays it.
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None and loop.is_running():
        # Caller is responsible for awaiting the returned task if ordering
        # matters; store mutations mostly emit after their transaction.
        loop.create_task(publish(event_type, data, persist=persist))
        return envelope(event_type, data)
    if persist:
        from palimind.events.hub import hub

        return hub.publish_threadsafe(STREAM, envelope(event_type, data), persist=True)
    return envelope(event_type, data)
