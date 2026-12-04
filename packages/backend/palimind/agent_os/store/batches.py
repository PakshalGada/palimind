"""Multi-recipient delivery requests and reply batches."""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain.models import utc_now
from palimind.agent_os.store import schema


def set_request(
    delivery_id: str,
    request_id: str,
    *,
    parent_agent_id: str,
    parent_thread_id: str,
) -> None:
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_delivery_meta "
                "(delivery_id, request_id, parent_agent_id, parent_thread_id) "
                "VALUES (?, ?, ?, ?) "
                "ON CONFLICT(delivery_id) DO UPDATE SET request_id = excluded.request_id, "
                "parent_agent_id = excluded.parent_agent_id, "
                "parent_thread_id = excluded.parent_thread_id",
                (
                    str(delivery_id),
                    str(request_id),
                    str(parent_agent_id or ""),
                    str(parent_thread_id or ""),
                ),
            )
    finally:
        conn.close()


def get_request(delivery_id: str) -> dict[str, Any] | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_delivery_meta WHERE delivery_id = ?",
            (str(delivery_id),),
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row is not None else None


def deliveries_for_request(request_id: str) -> list[dict[str, Any]]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT d.*, m.request_id, m.parent_agent_id, m.parent_thread_id "
            "FROM agent_os_deliveries d JOIN agent_os_delivery_meta m "
            "ON m.delivery_id = d.id WHERE m.request_id = ? ORDER BY d.created_at",
            (str(request_id),),
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def create_batch(
    request_id: str, *, parent_agent_id: str, parent_thread_id: str
) -> dict[str, Any]:
    now = utc_now()
    with schema.ensure_schema() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO agent_os_delivery_batches "
            "(request_id, parent_agent_id, parent_thread_id, status, created_at) "
            "VALUES (?, ?, ?, 'waiting', ?)",
            (str(request_id), str(parent_agent_id), str(parent_thread_id), now),
        )
        row = conn.execute(
            "SELECT * FROM agent_os_delivery_batches WHERE request_id = ?",
            (str(request_id),),
        ).fetchone()
    return dict(row) if row is not None else {}


def get_batch(request_id: str) -> dict[str, Any] | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_delivery_batches WHERE request_id = ?",
            (str(request_id),),
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row is not None else None


def claim_batch(request_id: str) -> bool:
    now = utc_now()
    with schema.ensure_schema() as conn:
        cur = conn.execute(
            "UPDATE agent_os_delivery_batches SET status = 'aggregating', aggregated_at = ? "
            "WHERE request_id = ? AND status = 'waiting'",
            (now, str(request_id)),
        )
        return cur.rowcount > 0


def finish_batch(request_id: str, *, parent_run_id: str = "") -> None:
    with schema.ensure_schema() as conn:
        conn.execute(
            "UPDATE agent_os_delivery_batches SET status = 'aggregated', parent_run_id = ? "
            "WHERE request_id = ?",
            (str(parent_run_id or ""), str(request_id)),
        )


__all__ = [
    "claim_batch",
    "create_batch",
    "deliveries_for_request",
    "finish_batch",
    "get_batch",
    "get_request",
    "set_request",
]
