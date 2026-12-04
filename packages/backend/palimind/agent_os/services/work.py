"""Goals, tasks and task runs.

The work graph is the product's unit of work:

    Goal -> Task -> Run -> Review

Creating a task does not run it.  Moving it to ``queued`` (or calling
``run_task``) creates a run with the task's brief.  A completed run becomes an
outcome review when the task asks for human judgement.
"""

from __future__ import annotations

import asyncio
from typing import Any

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import ConflictError, NotFoundError, ValidationError
from palimind.agent_os.domain.models import (
    Goal,
    GoalStatus,
    Message,
    Run,
    RunStatus,
    Task,
    TaskStatus,
    Thread,
    ThreadKind,
    utc_now,
)
from palimind.agent_os.engine.loop import AgentEngine, RunControl
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import read_models, run_manager
from palimind.agent_os.services import reviews as review_service
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import reviews as review_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import threads as thread_store
from palimind.agent_os.store import work as work_store

_TERMINAL = {TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED}
_ALLOWED: dict[TaskStatus, set[TaskStatus]] = {
    TaskStatus.BACKLOG: {TaskStatus.QUEUED, TaskStatus.CANCELLED},
    TaskStatus.QUEUED: {TaskStatus.BACKLOG, TaskStatus.RUNNING, TaskStatus.CANCELLED},
    TaskStatus.RUNNING: {
        TaskStatus.WAITING,
        TaskStatus.REVIEW,
        TaskStatus.COMPLETED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    },
    TaskStatus.WAITING: {
        TaskStatus.RUNNING,
        TaskStatus.REVIEW,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    },
    TaskStatus.REVIEW: {
        TaskStatus.COMPLETED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
        TaskStatus.QUEUED,
    },
    TaskStatus.COMPLETED: {TaskStatus.QUEUED},
    TaskStatus.FAILED: {TaskStatus.QUEUED},
    TaskStatus.CANCELLED: {TaskStatus.QUEUED},
}


def _string(value: Any, default: str = "") -> str:
    return str(value).strip() if value is not None else default


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _epoch(value: str | None) -> float | None:
    if not value:
        return None
    from datetime import datetime

    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _publish(event_type: str, data: dict[str, Any]) -> None:
    try:
        ev.publish_sync(event_type, data)
    except Exception:  # noqa: BLE001 - the row is the source of truth
        pass


def _refresh_goal_progress(goal: Goal) -> Goal:
    progress = work_store.goal_progress(goal.id)
    if goal.progress != progress:
        goal.progress = progress
        goal = work_store.update_goal(goal)
    return goal


def goal_view(goal: Goal) -> dict[str, Any]:
    goal = _refresh_goal_progress(goal)
    agent = agent_store.get_agent(goal.agent_id)
    counts = work_store.goal_counts(goal.id)
    data = goal.to_dict()
    data.update(
        {
            "agent": read_models.agent_ref(agent),
            "counts": counts,
            "progress": goal.progress,
        }
    )
    return data


def task_view(task: Task) -> dict[str, Any]:
    agent = agent_store.get_agent(task.agent_id)
    goal = work_store.get_goal(task.goal_id) if task.goal_id else None
    runs = run_store.list_runs(agent_id=task.agent_id, task_id=task.id, limit=10)
    latest = runs[0] if runs else None
    pending = review_store.pending_for_run(latest.id) if latest is not None else None
    data = task.to_dict()
    data.update(
        {
            "agent": read_models.agent_ref(agent),
            "goal": (
                {
                    "id": goal.id,
                    "title": goal.title,
                    "status": goal.status.value,
                    "progress": goal.progress,
                }
                if goal is not None
                else None
            ),
            "latest_run": latest.to_dict() if latest is not None else None,
            "latest_run_id": latest.id if latest is not None else "",
            "latest_run_status": latest.status.value if latest is not None else "",
            "pending_review": read_models.review_view(pending) if pending is not None else None,
            "runs": [run.to_dict() for run in runs],
            "open": task.status not in _TERMINAL,
            "due_epoch": _epoch(task.due_at),
        }
    )
    return data


# ── goals ────────────────────────────────────────────────────────────────


def create_goal(agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    agent_service.get_agent(agent_id)
    title = _string(payload.get("title"))
    if not title:
        raise ValidationError("Goal title is required")
    goal = work_store.new_goal(
        agent_id,
        title=title,
        intent=_string(payload.get("intent")),
        success_criteria=_string(payload.get("success_criteria")),
        cadence=_string(payload.get("cadence"), "none") or "none",
        schedule=_string(payload.get("schedule")),
        autonomy=_string(payload.get("autonomy"), "ask") or "ask",
    )
    goal.budget = _dict(payload.get("budget"))
    work_store.create_goal(goal)
    if goal.cadence in ("cron", "interval", "once") and goal.schedule:
        from palimind.agent_os.services import triggers as trigger_service

        goal_payload = {
            "target_type": "goal",
            "target_id": goal.id,
            "kind": "schedule",
            "schedule": goal.schedule,
            "template": f"{goal.title}\n\n{goal.intent}" if goal.intent else goal.title,
            "filter": {"auto_run": True},
        }
        trigger_service.create_trigger(agent_id, goal_payload)
        goal = work_store.require_goal(goal.id)
    view = goal_view(goal)
    _publish(ev.GOAL_CREATED, view)
    _publish(ev.WORK_CHANGED, {"scope": "goal", "id": goal.id})
    return view


def get_goal(goal_id: str) -> dict[str, Any]:
    return goal_view(work_store.require_goal(goal_id))


def list_goals(
    agent_id: str = "",
    *,
    status: str = "",
    limit: int = 100,
    cursor: str = "",
) -> dict[str, Any]:
    goals, next_cursor = work_store.list_goals(
        agent_id=agent_id, status=status, limit=limit, cursor=cursor
    )
    return {"goals": [goal_view(goal) for goal in goals], "next_cursor": next_cursor}


def update_goal(goal_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    goal = work_store.require_goal(goal_id)
    if "title" in payload:
        title = _string(payload.get("title"))
        if not title:
            raise ValidationError("Goal title cannot be empty")
        goal.title = title
    if "intent" in payload:
        goal.intent = _string(payload.get("intent"))
    if "success_criteria" in payload:
        goal.success_criteria = _string(payload.get("success_criteria"))
    if "cadence" in payload:
        goal.cadence = _string(payload.get("cadence"), "none") or "none"
    if "schedule" in payload:
        goal.schedule = _string(payload.get("schedule"))
    if "autonomy" in payload:
        goal.autonomy = _string(payload.get("autonomy"), "ask") or "ask"
    if "budget" in payload:
        goal.budget = _dict(payload.get("budget"))
    if "next_review_at" in payload:
        goal.next_review_at = _string(payload.get("next_review_at")) or None
    work_store.update_goal(goal)
    _sync_goal_trigger(goal)
    view = goal_view(goal)
    _publish(ev.GOAL_UPDATED, view)
    return view


def _sync_goal_trigger(goal: Goal) -> None:
    """Keep a standing goal's schedule and its trigger in sync."""
    from palimind.agent_os.services import triggers as trigger_service

    scheduled = goal.cadence in ("cron", "interval", "once") and bool(goal.schedule)
    if goal.trigger_id and not scheduled:
        try:
            trigger_service.set_enabled(goal.trigger_id, False)
        except Exception:  # noqa: BLE001
            pass
        goal.trigger_id = ""
        goal.next_review_at = None
        work_store.update_goal(goal)
        return
    if goal.trigger_id and scheduled:
        try:
            trigger_service.update_trigger(
                goal.trigger_id,
                {
                    "schedule": goal.schedule,
                    "template": f"{goal.title}\n\n{goal.intent}" if goal.intent else goal.title,
                },
            )
        except Exception:  # noqa: BLE001
            pass
        refreshed = work_store.get_goal(goal.id)
        if refreshed is not None:
            goal.next_review_at = refreshed.next_review_at
        return
    if scheduled and not goal.trigger_id:
        trigger_service.create_trigger(
            goal.agent_id,
            {
                "target_type": "goal",
                "target_id": goal.id,
                "kind": "schedule",
                "schedule": goal.schedule,
                "template": f"{goal.title}\n\n{goal.intent}" if goal.intent else goal.title,
                "filter": {"auto_run": True},
            },
        )


def _set_goal_status(goal_id: str, status: GoalStatus) -> dict[str, Any]:
    goal = work_store.require_goal(goal_id)
    if status is GoalStatus.COMPLETED:
        open_tasks = work_store.open_tasks_for_goal(goal.id)
        if open_tasks:
            raise ConflictError(
                "A goal can only be completed when all of its tasks are terminal"
            )
        goal.closed_at = utc_now()
    elif goal.status is GoalStatus.COMPLETED and status is GoalStatus.ACTIVE:
        goal.closed_at = None
    goal.status = status
    work_store.update_goal(goal)
    if goal.trigger_id:
        from palimind.agent_os.services import triggers as trigger_service

        try:
            trigger_service.set_enabled(goal.trigger_id, status is GoalStatus.ACTIVE)
        except Exception:  # noqa: BLE001
            pass
    view = goal_view(goal)
    _publish(
        ev.GOAL_COMPLETED if status is GoalStatus.COMPLETED else ev.GOAL_UPDATED,
        view,
    )
    return view


def pause_goal(goal_id: str) -> dict[str, Any]:
    return _set_goal_status(goal_id, GoalStatus.PAUSED)


def resume_goal(goal_id: str) -> dict[str, Any]:
    return _set_goal_status(goal_id, GoalStatus.ACTIVE)


def complete_goal(goal_id: str) -> dict[str, Any]:
    return _set_goal_status(goal_id, GoalStatus.COMPLETED)


def delete_goal(goal_id: str) -> dict[str, Any]:
    goal = work_store.require_goal(goal_id)
    work_store.delete_goal(goal.id)
    _publish(ev.GOAL_UPDATED, {"goal_id": goal.id, "deleted": True})
    _publish(ev.WORK_CHANGED, {"scope": "goal", "id": goal.id, "deleted": True})
    return {"deleted": True, "goal_id": goal.id}


# ── tasks ────────────────────────────────────────────────────────────────


def create_task(agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    agent_service.get_agent(agent_id)
    title = _string(payload.get("title"))
    if not title:
        raise ValidationError("Task title is required")
    goal_id = _string(payload.get("goal_id"))
    if goal_id:
        goal = work_store.get_goal(goal_id)
        if goal is None:
            raise NotFoundError(f"Goal not found: {goal_id}")
        if goal.agent_id != agent_id:
            raise ValidationError("That goal belongs to another agent")
    try:
        priority = int(payload.get("priority") or 0)
    except (TypeError, ValueError):
        priority = 0
    metadata = _dict(payload.get("metadata"))
    if "needs_review" not in metadata:
        metadata["needs_review"] = True
    task = work_store.new_task(
        agent_id,
        title=title,
        brief=_string(payload.get("brief")),
        goal_id=goal_id,
        origin=_string(payload.get("origin"), "user") or "user",
        priority=priority,
        metadata=metadata,
    )
    task.group_id = _string(payload.get("group_id"))
    task.parent_task_id = _string(payload.get("parent_task_id"))
    if payload.get("due_at"):
        task.due_at = _string(payload.get("due_at"))
    status = _string(payload.get("status"), TaskStatus.BACKLOG.value)
    if status and status != TaskStatus.BACKLOG.value:
        try:
            task.status = TaskStatus(status)
        except ValueError as exc:
            raise ValidationError(f"Unknown task status: {status}") from exc
    work_store.create_task(task)
    view = task_view(task)
    _publish(ev.TASK_CREATED, view)
    _publish(ev.WORK_CHANGED, {"scope": "task", "id": task.id})
    return view


def get_task(task_id: str) -> dict[str, Any]:
    return task_view(work_store.require_task(task_id))


def list_tasks(
    *,
    agent_id: str = "",
    goal_id: str = "",
    status: str = "",
    origin: str = "",
    limit: int = 100,
    cursor: str = "",
) -> dict[str, Any]:
    tasks, next_cursor = work_store.list_tasks(
        agent_id=agent_id,
        goal_id=goal_id,
        status=status,
        origin=origin,
        limit=limit,
        cursor=cursor,
    )
    return {"tasks": [task_view(task) for task in tasks], "next_cursor": next_cursor}


def update_task(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    task = work_store.require_task(task_id)
    if "title" in payload:
        title = _string(payload.get("title"))
        if not title:
            raise ValidationError("Task title cannot be empty")
        task.title = title
    if "brief" in payload:
        task.brief = _string(payload.get("brief"))
    if "goal_id" in payload:
        goal_id = _string(payload.get("goal_id"))
        if goal_id:
            goal = work_store.get_goal(goal_id)
            if goal is None:
                raise NotFoundError(f"Goal not found: {goal_id}")
            if goal.agent_id != task.agent_id:
                raise ValidationError("That goal belongs to another agent")
        task.goal_id = goal_id
    if "priority" in payload:
        try:
            task.priority = int(payload.get("priority") or 0)
        except (TypeError, ValueError) as exc:
            raise ValidationError("priority must be an integer") from exc
    if "group_id" in payload:
        task.group_id = _string(payload.get("group_id"))
    if "parent_task_id" in payload:
        task.parent_task_id = _string(payload.get("parent_task_id"))
    if "due_at" in payload:
        task.due_at = _string(payload.get("due_at")) or None
    if "metadata" in payload:
        task.metadata = _dict(payload.get("metadata"))
    if "status" in payload:
        _transition(task, _string(payload.get("status")))
    work_store.update_task(task)
    view = task_view(task)
    _publish(ev.TASK_UPDATED, view)
    _publish(ev.WORK_CHANGED, {"scope": "task", "id": task.id})
    return view


def _transition(task: Task, status: str) -> None:
    if not status:
        return
    try:
        target = TaskStatus(status)
    except ValueError as exc:
        raise ValidationError(f"Unknown task status: {status}") from exc
    if target == task.status:
        return
    if target not in _ALLOWED.get(task.status, set()):
        raise ConflictError(f"Cannot move a task from {task.status.value} to {target.value}")
    now = utc_now()
    task.status = target
    if target is TaskStatus.RUNNING:
        task.started_at = task.started_at or now
    if target in _TERMINAL:
        task.finished_at = now
    if target is TaskStatus.QUEUED:
        task.finished_at = None
        task.error = ""


def move_task(task_id: str, status: str) -> dict[str, Any]:
    task = work_store.require_task(task_id)
    _transition(task, status)
    work_store.update_task(task)
    view = task_view(task)
    _publish(ev.TASK_UPDATED, view)
    _publish(ev.WORK_CHANGED, {"scope": "task", "id": task.id})
    return view


def _finalize_task(task_id: str, run: Run, thread: Thread, agent: Any) -> Task:
    task = work_store.require_task(task_id)
    # A reassignment bumps the revision and changes the owner.  The old
    # worker's result must not complete the corrected request.
    if str(task.agent_id) != str(run.agent_id):
        return task
    if run.status is RunStatus.COMPLETED:
        needs_review = bool(task.metadata.get("needs_review", True)) and bool(
            (run.output or "").strip()
        )
        if needs_review:
            review_service.create_outcome(agent, run, thread, task=task)
            task.status = TaskStatus.REVIEW
        else:
            task.status = TaskStatus.COMPLETED
    elif run.status is RunStatus.CANCELLED:
        task.status = TaskStatus.CANCELLED
    else:
        task.status = TaskStatus.FAILED
        task.error = run.error or "Run failed"
    task.finished_at = utc_now()
    work_store.update_task(task)
    if task.group_id:
        try:
            from palimind.agent_os.services import groups as group_service

            group_service.on_task_finalized(task, run)
        except Exception:  # noqa: BLE001 - channel delivery is best effort
            pass
    if task.metadata.get("trigger_id"):
        try:
            from palimind.agent_os.services import routines as routine_service

            routine_service.on_task_finalized(task, run)
        except Exception:  # noqa: BLE001 - flow handoff is best effort
            pass
    view = task_view(task)
    _publish(ev.TASK_UPDATED, view)
    _publish(ev.WORK_CHANGED, {"scope": "task", "id": task.id})
    if task.goal_id:
        goal = work_store.get_goal(task.goal_id)
        if goal is not None:
            _refresh_goal_progress(goal)
            _publish(ev.GOAL_UPDATED, goal_view(goal))
    return task


async def _execute_task(
    engine: AgentEngine,
    agent: Any,
    thread: Thread,
    run: Run,
    task: Task,
    text: str,
    control: RunControl,
    delivery_id: str = "",
) -> None:
    try:
        from palimind.agent_os.services.failover import run_with_failover

        await run_with_failover(engine, agent, thread, run, text, control)
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001 - engine records run.failed
        pass
    final = run_store.get_run(run.id) or run
    if delivery_id:
        from palimind.agent_os.store import deliveries as delivery_store

        status = str(getattr(final.status, "value", final.status))
        delivery_store.mark_terminal(
            delivery_id,
            "completed" if status == "completed" else status,
            answer=final.output or "",
            error=final.error or "",
            run_id=final.id,
        )
    _finalize_task(task.id, final, thread, agent)


def run_task(
    task_id: str,
    *,
    wait: bool = False,
    engine: AgentEngine | None = None,
) -> dict[str, Any]:
    task = work_store.require_task(task_id)
    if task.status is TaskStatus.RUNNING:
        raise ConflictError("This task is already running")
    if task.status in (TaskStatus.COMPLETED, TaskStatus.REVIEW):
        raise ConflictError("Reopen the task before running it again")
    agent = agent_service.get_agent(task.agent_id)
    if agent.hidden_at:
        raise ValidationError("This agent is hidden. Restore it before running work.")
    active = run_store.list_runs(
        agent_id=task.agent_id, task_id=task.id, status="running,waiting", limit=1
    )
    if active:
        raise ConflictError("This task already has an active run")

    if task.thread_id:
        thread = thread_store.get_thread(task.thread_id)
        if thread is None or thread.agent_id != agent.id:
            thread = None
    else:
        thread = None
    if thread is None:
        thread = thread_store.create_thread(
            agent.id, title=task.title[:70], kind=ThreadKind.TASK
        )
        task.thread_id = thread.id

    text = task.brief or task.title
    message = Message(
        id=ids.message_id(),
        thread_id=thread.id,
        author_kind="user",
        author_id="user",
        role="user",
        content=text,
        task_id=task.id,
    )
    thread_store.append_message(message)

    run = run_store.create_run(
        agent.id,
        thread_id=thread.id,
        task_id=task.id,
        input=text,
        provider=agent.model.provider,
        model=agent.model.model,
    )
    from palimind.agent_os.store import deliveries as delivery_store

    delivery = delivery_store.create(
        agent.id,
        text=text,
        thread_id=thread.id,
        task_id=task.id,
        lane="task",
    )
    delivery_store.mark_running(
        delivery["id"], run_id=run.id, message_id=message.id
    )
    task.status = TaskStatus.RUNNING
    task.started_at = utc_now()
    task.finished_at = None
    task.error = ""
    work_store.update_task(task)
    view = task_view(task)
    _publish(ev.TASK_UPDATED, view)
    _publish(ev.WORK_CHANGED, {"scope": "task", "id": task.id})

    control = RunControl(run_id=run.id, thread_id=thread.id, agent_id=agent.id)
    engine = engine or AgentEngine()
    job = asyncio.create_task(
        _execute_task(engine, agent, thread, run, task, text, control, delivery["id"])
    )
    run_manager.register(control, job)

    if wait:
        return {
            "task": view,
            "run": run,
            "thread": thread,
            "message": message,
            "task_job": job,
        }
    return {
        "task": view,
        "run_id": run.id,
        "thread": thread.to_dict(),
        "message": message.to_dict(),
    }


async def run_task_and_wait(
    task_id: str,
    *,
    engine: AgentEngine | None = None,
) -> dict[str, Any]:
    result = run_task(task_id, wait=True, engine=engine)
    job = result.get("task_job")
    if isinstance(job, asyncio.Task):
        await job
    run = run_store.get_run(str(result["run"].id)) or result["run"]
    return {
        "task": task_view(work_store.require_task(task_id)),
        "run": run.to_dict(),
        "thread": result["thread"].to_dict(),
        "messages": [
            message.to_dict()
            for message in thread_store.list_messages(result["thread"].id)
        ],
    }


def stop_task(task_id: str) -> dict[str, Any]:
    task = work_store.require_task(task_id)
    runs = run_store.list_runs(
        agent_id=task.agent_id, task_id=task.id, status="running,waiting", limit=1
    )
    if runs:
        run_manager.stop(runs[0].id)
    return get_task(task.id)


def close_task(task_id: str) -> dict[str, Any]:
    task = work_store.require_task(task_id)
    if task.status is TaskStatus.RUNNING:
        raise ConflictError("Stop the run before closing the task")
    latest = run_store.list_runs(agent_id=task.agent_id, task_id=task.id, limit=1)
    if latest:
        pending = review_store.pending_for_run(latest[0].id)
        if pending is not None:
            raise ConflictError("Resolve the pending review before closing the task")
    task.status = TaskStatus.COMPLETED
    task.finished_at = utc_now()
    work_store.update_task(task)
    view = task_view(task)
    _publish(ev.TASK_UPDATED, view)
    _publish(ev.WORK_CHANGED, {"scope": "task", "id": task.id})
    return view


def reopen_task(task_id: str) -> dict[str, Any]:
    task = work_store.require_task(task_id)
    task.status = TaskStatus.QUEUED
    task.finished_at = None
    task.error = ""
    work_store.update_task(task)
    if task.goal_id:
        goal = work_store.get_goal(task.goal_id)
        if goal is not None and goal.status is GoalStatus.COMPLETED:
            goal.status = GoalStatus.ACTIVE
            goal.closed_at = None
            work_store.update_goal(goal)
    view = task_view(task)
    _publish(ev.TASK_UPDATED, view)
    _publish(ev.WORK_CHANGED, {"scope": "task", "id": task.id})
    return view


def reassign_task(task_id: str, agent_id: str) -> dict[str, Any]:
    task = work_store.require_task(task_id)
    agent_service.get_agent(agent_id)
    if task.goal_id:
        goal = work_store.get_goal(task.goal_id)
        if goal is not None and goal.agent_id != agent_id:
            raise ValidationError("Unlink the goal before reassigning to another agent")
    task.agent_id = agent_id
    task.thread_id = ""
    try:
        task.metadata["revision"] = int(task.metadata.get("revision") or 1) + 1
    except (TypeError, ValueError):
        task.metadata["revision"] = 2
    work_store.update_task(task)
    view = task_view(task)
    _publish(ev.TASK_ASSIGNED, view)
    _publish(ev.TASK_UPDATED, view)
    return view


def complete_task_from_review(task_id: str) -> None:
    task = work_store.get_task(task_id)
    if task is None:
        return
    task.status = TaskStatus.COMPLETED
    task.finished_at = utc_now()
    work_store.update_task(task)
    _publish(ev.TASK_UPDATED, task_view(task))
    _publish(ev.WORK_CHANGED, {"scope": "task", "id": task.id})


def fail_task_from_review(task_id: str, *, error: str = "Outcome blocked") -> None:
    task = work_store.get_task(task_id)
    if task is None:
        return
    task.status = TaskStatus.FAILED
    task.error = error
    task.finished_at = utc_now()
    work_store.update_task(task)
    _publish(ev.TASK_UPDATED, task_view(task))
    _publish(ev.WORK_CHANGED, {"scope": "task", "id": task.id})


__all__ = [
    "close_task",
    "complete_goal",
    "complete_task_from_review",
    "create_goal",
    "create_task",
    "delete_goal",
    "fail_task_from_review",
    "get_goal",
    "get_task",
    "goal_view",
    "list_goals",
    "list_tasks",
    "move_task",
    "pause_goal",
    "reassign_task",
    "reopen_task",
    "resume_goal",
    "run_task",
    "run_task_and_wait",
    "stop_task",
    "task_view",
    "update_goal",
    "update_task",
]
