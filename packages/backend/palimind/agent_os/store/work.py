"""Goals and tasks: the durable work graph.

A task has one owner agent and at most one goal.  A run belongs to a task (or
to a chat thread for direct chat runs).  Deleting a goal archives its tasks and
never deletes run history.
"""

from __future__ import annotations

import base64
import json
import sqlite3
from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import NotFoundError
from palimind.agent_os.domain.models import (
    Goal,
    Task,
    TaskOrigin,
    TaskStatus,
    utc_now,
)
from palimind.agent_os.store import schema

_TASK_TERMINAL = {
    TaskStatus.COMPLETED,
    TaskStatus.FAILED,
    TaskStatus.CANCELLED,
}
_GOAL_FIELDS = (
    "id",
    "agent_id",
    "title",
    "status",
    "cadence",
    "progress",
    "next_review_at",
    "created_at",
    "closed_at",
)
_TASK_FIELDS = (
    "id",
    "agent_id",
    "goal_id",
    "group_id",
    "thread_id",
    "title",
    "status",
    "priority",
    "origin",
    "parent_task_id",
    "due_at",
    "created_at",
    "updated_at",
)


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _loads(value: str, fallback: object) -> object:
    try:
        parsed = json.loads(value or "null")
    except (TypeError, json.JSONDecodeError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def _goal(row: sqlite3.Row) -> Goal:
    try:
        data = json.loads(row["data"] or "{}")
    except (TypeError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.update(
        {
            "id": row["id"],
            "agent_id": row["agent_id"],
            "title": row["title"],
            "status": row["status"],
            "cadence": row["cadence"],
            "progress": row["progress"],
            "next_review_at": row["next_review_at"],
            "created_at": row["created_at"],
            "closed_at": row["closed_at"],
        }
    )
    return Goal.from_dict(data)


def _task(row: sqlite3.Row) -> Task:
    try:
        data = json.loads(row["data"] or "{}")
    except (TypeError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.update(
        {
            "id": row["id"],
            "agent_id": row["agent_id"],
            "goal_id": row["goal_id"] or "",
            "group_id": row["group_id"] or "",
            "thread_id": row["thread_id"] or "",
            "title": row["title"],
            "status": row["status"],
            "priority": row["priority"],
            "origin": row["origin"],
            "parent_task_id": row["parent_task_id"] or "",
            "due_at": row["due_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    )
    return Task.from_dict(data)


def _goal_config(goal: Goal) -> str:
    data = goal.to_dict()
    for key in _GOAL_FIELDS:
        data.pop(key, None)
    return _json(data)


def _task_config(task: Task) -> str:
    data = task.to_dict()
    for key in _TASK_FIELDS:
        data.pop(key, None)
    return _json(data)


def encode_cursor(created_at: str, row_id: str) -> str:
    raw = f"{created_at}|{row_id}".encode()
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_cursor(cursor: str) -> tuple[str, str] | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None
    created_at, _, row_id = raw.partition("|")
    if not created_at or not row_id:
        return None
    return created_at, row_id


# ── goals ────────────────────────────────────────────────────────────────


def create_goal(goal: Goal) -> Goal:
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO agent_os_goals
                    (id, agent_id, title, status, cadence, progress,
                     next_review_at, data, created_at, closed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    goal.id,
                    goal.agent_id,
                    goal.title,
                    goal.status.value,
                    goal.cadence,
                    goal.progress,
                    goal.next_review_at,
                    _goal_config(goal),
                    goal.created_at,
                    goal.closed_at,
                ),
            )
    finally:
        conn.close()
    return goal


def get_goal(goal_id: str) -> Goal | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_goals WHERE id = ?", (str(goal_id),)
        ).fetchone()
    finally:
        conn.close()
    return _goal(row) if row is not None else None


def require_goal(goal_id: str) -> Goal:
    goal = get_goal(goal_id)
    if goal is None:
        raise NotFoundError(f"Goal not found: {goal_id}")
    return goal


def update_goal(goal: Goal) -> Goal:
    conn = schema.ensure_schema()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE agent_os_goals
                   SET title = ?, status = ?, cadence = ?, progress = ?,
                       next_review_at = ?, data = ?, closed_at = ?
                 WHERE id = ?
                """,
                (
                    goal.title,
                    goal.status.value,
                    goal.cadence,
                    goal.progress,
                    goal.next_review_at,
                    _goal_config(goal),
                    goal.closed_at,
                    goal.id,
                ),
            )
            if cursor.rowcount == 0:
                raise NotFoundError(f"Goal not found: {goal.id}")
    finally:
        conn.close()
    return goal


def list_goals(
    *,
    agent_id: str = "",
    status: str = "",
    limit: int = 100,
    cursor: str = "",
) -> tuple[list[Goal], str]:
    conn = schema.ensure_schema()
    try:
        clauses: list[str] = []
        params: list[object] = []
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(str(agent_id))
        if status:
            clauses.append("status = ?")
            params.append(str(status))
        boundary = decode_cursor(cursor)
        if boundary is not None:
            clauses.append("(created_at < ? OR (created_at = ? AND id < ?))")
            params.extend([boundary[0], boundary[0], boundary[1]])
        sql = "SELECT * FROM agent_os_goals"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        limit = max(1, min(int(limit), 200))
        params.append(limit + 1)
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    goals = [_goal(row) for row in rows[:limit]]
    next_cursor = (
        encode_cursor(goals[-1].created_at, goals[-1].id)
        if len(rows) > limit and goals
        else ""
    )
    return goals, next_cursor


def list_goals_for_agent(agent_id: str, *, status: str = "", limit: int = 100) -> list[Goal]:
    return list_goals(agent_id=agent_id, status=status, limit=limit)[0]


def delete_goal(goal_id: str) -> bool:
    """Archive the goal's tasks (cancel + unlink) and remove the goal row."""
    goal = get_goal(goal_id)
    if goal is None:
        return False
    conn = schema.ensure_schema()
    try:
        with conn:
            tasks = conn.execute(
                "SELECT id, data, status FROM agent_os_tasks WHERE goal_id = ?", (goal_id,)
            ).fetchall()
            for row in tasks:
                if row["status"] in {item.value for item in _TASK_TERMINAL}:
                    continue
                try:
                    data = json.loads(row["data"] or "{}")
                except (TypeError, json.JSONDecodeError):
                    data = {}
                metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
                metadata["archived_from_goal"] = goal_id
                data["metadata"] = metadata
                conn.execute(
                    "UPDATE agent_os_tasks SET goal_id = NULL, status = ?, data = ? "
                    "WHERE id = ?",
                    (TaskStatus.CANCELLED.value, _json(data), row["id"]),
                )
            conn.execute("DELETE FROM agent_os_goals WHERE id = ?", (goal_id,))
    finally:
        conn.close()
    return True


# ── tasks ────────────────────────────────────────────────────────────────


def create_task(task: Task) -> Task:
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO agent_os_tasks
                    (id, agent_id, goal_id, group_id, thread_id, title, status,
                     priority, origin, parent_task_id, due_at, data, created_at,
                     updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task.id,
                    task.agent_id,
                    task.goal_id or None,
                    task.group_id or None,
                    task.thread_id or None,
                    task.title,
                    task.status.value,
                    task.priority,
                    task.origin.value,
                    task.parent_task_id or None,
                    task.due_at,
                    _task_config(task),
                    task.created_at,
                    task.updated_at,
                ),
            )
    finally:
        conn.close()
    return task


def get_task(task_id: str) -> Task | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_tasks WHERE id = ?", (str(task_id),)
        ).fetchone()
    finally:
        conn.close()
    return _task(row) if row is not None else None


def require_task(task_id: str) -> Task:
    task = get_task(task_id)
    if task is None:
        raise NotFoundError(f"Task not found: {task_id}")
    return task


def update_task(task: Task) -> Task:
    task.updated_at = utc_now()
    conn = schema.ensure_schema()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE agent_os_tasks
                   SET agent_id = ?, goal_id = ?, group_id = ?, thread_id = ?, title = ?,
                       status = ?, priority = ?, origin = ?, parent_task_id = ?,
                       due_at = ?, data = ?, updated_at = ?
                 WHERE id = ?
                """,
                (
                    task.agent_id,
                    task.goal_id or None,
                    task.group_id or None,
                    task.thread_id or None,
                    task.title,
                    task.status.value,
                    task.priority,
                    task.origin.value,
                    task.parent_task_id or None,
                    task.due_at,
                    _task_config(task),
                    task.updated_at,
                    task.id,
                ),
            )
            if cursor.rowcount == 0:
                raise NotFoundError(f"Task not found: {task.id}")
    finally:
        conn.close()
    return task


def list_tasks(
    *,
    agent_id: str = "",
    goal_id: str = "",
    group_id: str = "",
    status: str = "",
    origin: str = "",
    limit: int = 100,
    cursor: str = "",
) -> tuple[list[Task], str]:
    conn = schema.ensure_schema()
    try:
        clauses: list[str] = []
        params: list[object] = []
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(str(agent_id))
        if goal_id:
            clauses.append("goal_id = ?")
            params.append(str(goal_id))
        if group_id:
            clauses.append("group_id = ?")
            params.append(str(group_id))
        if status:
            statuses = [item.strip() for item in str(status).split(",") if item.strip()]
            clauses.append("status IN (" + ",".join("?" for _ in statuses) + ")")
            params.extend(statuses)
        if origin:
            clauses.append("origin = ?")
            params.append(str(origin))
        boundary = decode_cursor(cursor)
        if boundary is not None:
            clauses.append("(created_at < ? OR (created_at = ? AND id < ?))")
            params.extend([boundary[0], boundary[0], boundary[1]])
        sql = "SELECT * FROM agent_os_tasks"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
        limit = max(1, min(int(limit), 500))
        params.append(limit + 1)
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    tasks = [_task(row) for row in rows[:limit]]
    next_cursor = (
        encode_cursor(tasks[-1].created_at, tasks[-1].id)
        if len(rows) > limit and tasks
        else ""
    )
    return tasks, next_cursor


def tasks_for_goal(goal_id: str, *, include_terminal: bool = True) -> list[Task]:
    tasks, _ = list_tasks(goal_id=goal_id, limit=500)
    if include_terminal:
        return tasks
    return [task for task in tasks if task.status not in _TASK_TERMINAL]


def goal_counts(goal_id: str) -> dict[str, int]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS n FROM agent_os_tasks WHERE goal_id = ? GROUP BY status",
            (str(goal_id),),
        ).fetchall()
    finally:
        conn.close()
    counts = {str(row["status"]): int(row["n"]) for row in rows}
    counts["total"] = sum(counts.values())
    return counts


def goal_progress(goal_id: str) -> int:
    counts = goal_counts(goal_id)
    total = counts.get("total", 0)
    if total <= 0:
        return 0
    done = counts.get(TaskStatus.COMPLETED.value, 0)
    review = counts.get(TaskStatus.REVIEW.value, 0)
    return int(round(((done + review * 0.8) / total) * 100))


def open_tasks_for_goal(goal_id: str) -> list[Task]:
    tasks = tasks_for_goal(goal_id, include_terminal=False)
    return [task for task in tasks if task.status not in _TASK_TERMINAL]


def active_task_for_agent(agent_id: str) -> Task | None:
    for status in (TaskStatus.RUNNING.value, TaskStatus.WAITING.value):
        tasks, _ = list_tasks(agent_id=agent_id, status=status, limit=1)
        if tasks:
            return tasks[0]
    return None


def new_task(
    agent_id: str,
    *,
    title: str,
    brief: str = "",
    goal_id: str = "",
    origin: TaskOrigin | str = TaskOrigin.USER,
    priority: int = 0,
    metadata: dict[str, Any] | None = None,
) -> Task:
    now = utc_now()
    return Task(
        id=ids.task_id(),
        agent_id=agent_id,
        title=title,
        brief=brief,
        goal_id=goal_id,
        origin=origin if isinstance(origin, TaskOrigin) else TaskOrigin(str(origin)),
        priority=int(priority or 0),
        status=TaskStatus.BACKLOG,
        metadata=dict(metadata or {}),
        created_at=now,
        updated_at=now,
    )


def new_goal(
    agent_id: str,
    *,
    title: str,
    intent: str = "",
    success_criteria: str = "",
    cadence: str = "none",
    schedule: str = "",
    autonomy: str = "ask",
) -> Goal:
    return Goal(
        id=ids.goal_id(),
        agent_id=agent_id,
        title=title,
        intent=intent,
        success_criteria=success_criteria,
        cadence=cadence or "none",
        schedule=schedule,
        autonomy=autonomy,
    )
