"""Durable agent waits for Agent OS v2."""

from __future__ import annotations

import sqlite3
from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.models import utc_now
from palimind.agent_os.store import schema


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def create_wait(agent_id: str, note: str, *, routine_id: str = "") -> dict[str, Any]:
    wait_id = ids.new_id("wait")
    now = utc_now()
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_waits "
                "(id, agent_id, note, routine_id, status, created_at) "
                "VALUES (?, ?, ?, ?, 'open', ?)",
                (wait_id, str(agent_id), str(note or "")[:4000], str(routine_id or ""), now),
            )
    finally:
        conn.close()
    return {
        "id": wait_id,
        "agent_id": str(agent_id),
        "note": str(note or ""),
        "routine_id": str(routine_id or ""),
        "status": "open",
        "created_at": now,
        "woken_at": None,
        "closed_at": None,
    }


def list_waits(agent_id: str, *, status: str = "") -> list[dict[str, Any]]:
    conn = schema.ensure_schema()
    try:
        sql = "SELECT * FROM agent_os_waits WHERE agent_id = ?"
        params: list[Any] = [str(agent_id)]
        if status:
            sql += " AND status = ?"
            params.append(str(status))
        sql += " ORDER BY created_at ASC"
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [_row(row) for row in rows]


def get_wait(wait_id: str) -> dict[str, Any] | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_waits WHERE id = ?", (str(wait_id),)
        ).fetchone()
    finally:
        conn.close()
    return _row(row) if row is not None else None


def close_wait(wait_id: str) -> dict[str, Any] | None:
    now = utc_now()
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "UPDATE agent_os_waits SET status = 'closed', closed_at = ? "
                "WHERE id = ? AND status != 'closed'",
                (now, str(wait_id)),
            )
    finally:
        conn.close()
    return get_wait(wait_id)


def wake_waits(agent_id: str, *, routine_id: str = "") -> list[dict[str, Any]]:
    """Wake every open wait for an agent, optionally only one routine's waits."""
    now = utc_now()
    conn = schema.ensure_schema()
    try:
        sql = "SELECT * FROM agent_os_waits WHERE agent_id = ? AND status = 'open'"
        params: list[Any] = [str(agent_id)]
        if routine_id:
            sql += " AND (routine_id = '' OR routine_id = ?)"
            params.append(str(routine_id))
        rows = conn.execute(sql, params).fetchall()
        ids_to_wake = [str(row["id"]) for row in rows]
        with conn:
            for wait_id in ids_to_wake:
                conn.execute(
                    "UPDATE agent_os_waits SET status = 'woken', woken_at = ? WHERE id = ?",
                    (now, wait_id),
                )
    finally:
        conn.close()
    return [dict(row) for row in rows]


def open_count(agent_id: str) -> int:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM agent_os_waits WHERE agent_id = ? AND status = 'open'",
            (str(agent_id),),
        ).fetchone()
    finally:
        conn.close()
    return int(row[0] or 0) if row else 0


__all__ = [
    "close_wait",
    "create_wait",
    "get_wait",
    "list_waits",
    "open_count",
    "wake_waits",
]
