"""Routine flow links and webhook receipts for Agent OS v2."""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.models import utc_now
from palimind.agent_os.store import schema


def add_link(routine_id: str, target_agent_id: str) -> dict[str, Any]:
    item = {
        "id": ids.new_id("flow"),
        "routine_id": str(routine_id),
        "target_agent_id": str(target_agent_id),
        "created_at": utc_now(),
    }
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_routine_flows "
                "(id, routine_id, target_agent_id, created_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(routine_id, target_agent_id) DO NOTHING",
                (item["id"], item["routine_id"], item["target_agent_id"], item["created_at"]),
            )
    finally:
        conn.close()
    return item


def remove_link(routine_id: str, target_agent_id: str) -> bool:
    conn = schema.ensure_schema()
    try:
        with conn:
            cur = conn.execute(
                "DELETE FROM agent_os_routine_flows WHERE routine_id = ? AND target_agent_id = ?",
                (str(routine_id), str(target_agent_id)),
            )
    finally:
        conn.close()
    return cur.rowcount > 0


def list_links(routine_id: str) -> list[dict[str, Any]]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT * FROM agent_os_routine_flows WHERE routine_id = ? ORDER BY created_at",
            (str(routine_id),),
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def record_webhook_receipt(
    route_id: str, delivery_id: str, *, status: str = "fired", task_id: str = ""
) -> tuple[bool, dict[str, Any]]:
    now = utc_now()
    conn = schema.ensure_schema()
    try:
        with conn:
            cur = conn.execute(
                "INSERT OR IGNORE INTO agent_os_webhook_receipts "
                "(route_id, delivery_id, status, task_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (str(route_id), str(delivery_id), str(status), str(task_id), now),
            )
            row = conn.execute(
                "SELECT * FROM agent_os_webhook_receipts WHERE route_id = ? AND delivery_id = ?",
                (str(route_id), str(delivery_id)),
            ).fetchone()
    finally:
        conn.close()
    return (cur.rowcount > 0, dict(row) if row is not None else {})


def get_webhook_receipt(route_id: str, delivery_id: str) -> dict[str, Any] | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_webhook_receipts WHERE route_id = ? AND delivery_id = ?",
            (str(route_id), str(delivery_id)),
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row is not None else None


def list_webhook_receipts(route_id: str = "", *, limit: int = 100) -> list[dict[str, Any]]:
    conn = schema.ensure_schema()
    try:
        if route_id:
            rows = conn.execute(
                "SELECT * FROM agent_os_webhook_receipts WHERE route_id = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (str(route_id), max(1, min(int(limit or 100), 500))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agent_os_webhook_receipts ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit or 100), 500)),),
            ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


__all__ = [
    "add_link",
    "get_webhook_receipt",
    "list_links",
    "list_webhook_receipts",
    "record_webhook_receipt",
    "remove_link",
]
