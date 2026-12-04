"""Parent/child subagent links for Agent OS v2."""

from __future__ import annotations

import sqlite3
from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.models import utc_now
from palimind.agent_os.store import schema


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def create(
    parent_run_id: str,
    parent_agent_id: str,
    child_agent_id: str,
    *,
    depth: int,
    brief: str,
) -> dict[str, Any]:
    item = {
        "id": ids.new_id("subagent"),
        "parent_run_id": str(parent_run_id),
        "parent_agent_id": str(parent_agent_id),
        "child_agent_id": str(child_agent_id),
        "child_run_id": "",
        "child_thread_id": "",
        "depth": int(depth),
        "status": "queued",
        "brief": str(brief or "")[:8000],
        "result": "",
        "error": "",
        "created_at": utc_now(),
        "finished_at": None,
    }
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO agent_os_subagents
                    (id, parent_run_id, parent_agent_id, child_agent_id,
                     child_run_id, child_thread_id, depth, status, brief,
                     result, error, created_at, finished_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item["id"],
                    item["parent_run_id"],
                    item["parent_agent_id"],
                    item["child_agent_id"],
                    item["child_run_id"],
                    item["child_thread_id"],
                    item["depth"],
                    item["status"],
                    item["brief"],
                    item["result"],
                    item["error"],
                    item["created_at"],
                    item["finished_at"],
                ),
            )
    finally:
        conn.close()
    return item


def update(child_id: str, **fields: Any) -> dict[str, Any] | None:
    allowed = {
        "child_run_id",
        "child_thread_id",
        "status",
        "result",
        "error",
        "finished_at",
    }
    updates = {key: value for key, value in fields.items() if key in allowed}
    if not updates:
        return get(child_id)
    assignments = ", ".join(f"{key} = ?" for key in updates)
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                f"UPDATE agent_os_subagents SET {assignments} WHERE id = ?",
                (*updates.values(), str(child_id)),
            )
    finally:
        conn.close()
    return get(child_id)


def get(child_id: str) -> dict[str, Any] | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_subagents WHERE id = ?", (str(child_id),)
        ).fetchone()
    finally:
        conn.close()
    return _row(row) if row is not None else None


def list_for_run(parent_run_id: str) -> list[dict[str, Any]]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT * FROM agent_os_subagents WHERE parent_run_id = ? ORDER BY created_at ASC",
            (str(parent_run_id),),
        ).fetchall()
    finally:
        conn.close()
    return [_row(row) for row in rows]


def count_for_run(parent_run_id: str) -> int:
    return len(list_for_run(parent_run_id))


def mark_terminal(
    child_id: str,
    status: str,
    *,
    result: str = "",
    error: str = "",
    run_id: str = "",
) -> dict[str, Any] | None:
    return update(
        child_id,
        status=str(status),
        result=str(result or "")[:20_000],
        error=str(error or "")[:4000],
        child_run_id=str(run_id or (get(child_id) or {}).get("child_run_id") or ""),
        finished_at=utc_now(),
    )


__all__ = [
    "count_for_run",
    "create",
    "get",
    "list_for_run",
    "mark_terminal",
    "update",
]
