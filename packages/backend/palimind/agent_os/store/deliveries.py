"""Durable mailbox deliveries for Agent OS v2."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.models import utc_now
from palimind.agent_os.store import schema

TERMINAL = {"completed", "failed", "interrupted", "cancelled"}
HOLDS = {"agent-busy", "hidden", "archived", "usage-limit", "task-limit", "one-turn"}


def _row(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    try:
        item["attachments"] = json.loads(item.get("attachments") or "[]")
    except json.JSONDecodeError:
        item["attachments"] = []
    return item


def key_for(agent_id: str, client_message_id: str, *, lane: str = "chat") -> str:
    body = f"{agent_id}:{lane}:{client_message_id}".encode()
    return "sha256:" + hashlib.sha256(body).hexdigest()


def create(
    agent_id: str,
    *,
    text: str,
    thread_id: str = "",
    task_id: str = "",
    lane: str = "chat",
    client_message_id: str = "",
    attachments: list[dict[str, Any]] | None = None,
    status: str = "queued",
    hold_reason: str = "",
) -> dict[str, Any]:
    key = key_for(agent_id, client_message_id, lane=lane) if client_message_id else ""
    if key:
        existing = get_by_key(key)
        if existing is not None:
            return existing
    now = utc_now()
    delivery = {
        "id": ids.new_id("delivery"),
        "agent_id": str(agent_id),
        "thread_id": str(thread_id or ""),
        "task_id": str(task_id or ""),
        "lane": str(lane or "chat"),
        "client_message_id": str(client_message_id or ""),
        "idempotency_key": key or f"auto:{ids.new_id('delivery')}",
        "text": str(text or ""),
        "attachments": list(attachments or []),
        "status": str(status or "queued"),
        "hold_reason": str(hold_reason or ""),
        "attempts": 0,
        "run_id": "",
        "message_id": "",
        "answer": "",
        "error": "",
        "created_at": now,
        "started_at": None,
        "finished_at": None,
    }
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO agent_os_deliveries
                    (id, agent_id, thread_id, task_id, lane, client_message_id,
                     idempotency_key, text, attachments, status, hold_reason,
                     attempts, run_id, message_id, answer, error, created_at,
                     started_at, finished_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    delivery["id"],
                    delivery["agent_id"],
                    delivery["thread_id"],
                    delivery["task_id"],
                    delivery["lane"],
                    delivery["client_message_id"],
                    delivery["idempotency_key"],
                    delivery["text"],
                    json.dumps(delivery["attachments"], ensure_ascii=False),
                    delivery["status"],
                    delivery["hold_reason"],
                    delivery["attempts"],
                    delivery["run_id"],
                    delivery["message_id"],
                    delivery["answer"],
                    delivery["error"],
                    delivery["created_at"],
                    delivery["started_at"],
                    delivery["finished_at"],
                ),
            )
    except sqlite3.IntegrityError:
        existing = get_by_key(delivery["idempotency_key"])
        if existing is not None:
            return existing
        raise
    finally:
        conn.close()
    return delivery


def get(delivery_id: str) -> dict[str, Any] | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_deliveries WHERE id = ?", (str(delivery_id),)
        ).fetchone()
    finally:
        conn.close()
    return _row(row) if row is not None else None


def get_by_key(key: str) -> dict[str, Any] | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_deliveries WHERE idempotency_key = ?",
            (str(key),),
        ).fetchone()
    finally:
        conn.close()
    return _row(row) if row is not None else None


def get_by_run(run_id: str) -> dict[str, Any] | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_deliveries WHERE run_id = ? ORDER BY created_at DESC LIMIT 1",
            (str(run_id),),
        ).fetchone()
    finally:
        conn.close()
    return _row(row) if row is not None else None


def list_deliveries(
    agent_id: str = "",
    *,
    status: str = "",
    thread_id: str = "",
    limit: int = 100,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    args: list[Any] = []
    if agent_id:
        clauses.append("agent_id = ?")
        args.append(str(agent_id))
    if status:
        statuses = [item.strip() for item in status.split(",") if item.strip()]
        clauses.append("status IN (" + ",".join("?" for _ in statuses) + ")")
        args.extend(statuses)
    if thread_id:
        clauses.append("thread_id = ?")
        args.append(str(thread_id))
    sql = "SELECT * FROM agent_os_deliveries"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY created_at ASC LIMIT ?"
    args.append(max(1, min(int(limit or 100), 500)))
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(sql, args).fetchall()
    finally:
        conn.close()
    return [_row(row) for row in rows]


def update(delivery_id: str, **fields: Any) -> dict[str, Any] | None:
    allowed = {
        "thread_id",
        "task_id",
        "status",
        "hold_reason",
        "attempts",
        "run_id",
        "message_id",
        "answer",
        "error",
        "started_at",
        "finished_at",
    }
    updates = {key: value for key, value in fields.items() if key in allowed}
    if not updates:
        return get(delivery_id)
    assignments = ", ".join(f"{key} = ?" for key in updates)
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                f"UPDATE agent_os_deliveries SET {assignments} WHERE id = ?",
                (*updates.values(), str(delivery_id)),
            )
    finally:
        conn.close()
    return get(delivery_id)


def mark_running(delivery_id: str, *, run_id: str = "", message_id: str = "") -> dict[str, Any] | None:
    now = utc_now()
    return update(
        delivery_id,
        status="running",
        run_id=run_id,
        message_id=message_id,
        started_at=now,
        hold_reason="",
        attempts=1 + int((get(delivery_id) or {}).get("attempts") or 0),
    )


def mark_terminal(
    delivery_id: str,
    status: str,
    *,
    answer: str = "",
    error: str = "",
    run_id: str = "",
) -> dict[str, Any] | None:
    return update(
        delivery_id,
        status=str(status),
        answer=str(answer or "")[:20_000],
        error=str(error or "")[:4_000],
        run_id=str(run_id or (get(delivery_id) or {}).get("run_id") or ""),
        finished_at=utc_now(),
    )


def recover_orphans(active_run_ids: set[str] | None = None) -> list[dict[str, Any]]:
    """Mark starting/running deliveries whose run is not active as interrupted."""
    active = {str(item) for item in (active_run_ids or set())}
    recovered: list[dict[str, Any]] = []
    for delivery in list_deliveries(status="starting,running", limit=500):
        run_id = str(delivery.get("run_id") or "")
        if run_id and run_id in active:
            continue
        updated = mark_terminal(
            delivery["id"],
            "interrupted",
            error="OpenBot/PaliMind restarted before the delivery confirmed completion.",
            run_id=run_id,
        )
        if updated is not None:
            recovered.append(updated)
    return recovered


def prepare_retry(delivery_id: str) -> dict[str, Any] | None:
    delivery = get(delivery_id)
    if delivery is None:
        return None
    if delivery.get("status") not in ("failed", "interrupted", "cancelled"):
        raise ValueError("Only a failed, interrupted or cancelled delivery can be retried")
    return update(
        delivery_id,
        status="queued",
        hold_reason="",
        run_id="",
        message_id="",
        answer="",
        error="",
        started_at=None,
        finished_at=None,
    )


__all__ = [
    "HOLDS",
    "TERMINAL",
    "create",
    "get",
    "get_by_key",
    "get_by_run",
    "key_for",
    "list_deliveries",
    "mark_running",
    "mark_terminal",
    "prepare_retry",
    "recover_orphans",
    "update",
]
