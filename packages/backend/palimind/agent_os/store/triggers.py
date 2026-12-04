"""Trigger persistence and firing history."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import NotFoundError
from palimind.agent_os.domain.models import (
    Trigger,
    TriggerKind,
    TriggerTarget,
    utc_now,
)
from palimind.agent_os.store import schema

_COLUMNS = (
    "id",
    "target_type",
    "target_id",
    "kind",
    "schedule",
    "enabled",
    "next_fire_at",
    "last_fire_at",
    "created_at",
)


def _row(row: sqlite3.Row) -> Trigger:
    try:
        data = json.loads(row["data"] or "{}")
    except (TypeError, json.JSONDecodeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.update(
        {
            "id": row["id"],
            "target_type": row["target_type"],
            "target_id": row["target_id"],
            "kind": row["kind"],
            "schedule": row["schedule"],
            "enabled": bool(row["enabled"]),
            "next_fire_at": row["next_fire_at"],
            "last_fire_at": row["last_fire_at"],
            "created_at": row["created_at"],
        }
    )
    return Trigger.from_dict(data)


def _config(trigger: Trigger) -> str:
    data = trigger.to_dict()
    for key in _COLUMNS:
        data.pop(key, None)
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)


def create_trigger(trigger: Trigger) -> Trigger:
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_triggers "
                "(id, target_type, target_id, kind, schedule, enabled, next_fire_at, "
                " last_fire_at, data, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    trigger.id,
                    trigger.target_type.value,
                    trigger.target_id,
                    trigger.kind.value,
                    trigger.schedule,
                    1 if trigger.enabled else 0,
                    trigger.next_fire_at,
                    trigger.last_fire_at,
                    _config(trigger),
                    trigger.created_at,
                ),
            )
    finally:
        conn.close()
    return trigger


def get_trigger(trigger_id: str) -> Trigger | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_triggers WHERE id = ?", (str(trigger_id),)
        ).fetchone()
    finally:
        conn.close()
    return _row(row) if row is not None else None


def require_trigger(trigger_id: str) -> Trigger:
    trigger = get_trigger(trigger_id)
    if trigger is None:
        raise NotFoundError(f"Trigger not found: {trigger_id}")
    return trigger


def update_trigger(trigger: Trigger) -> Trigger:
    conn = schema.ensure_schema()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE agent_os_triggers
                   SET target_type = ?, target_id = ?, kind = ?, schedule = ?,
                       enabled = ?, next_fire_at = ?, last_fire_at = ?, data = ?
                 WHERE id = ?
                """,
                (
                    trigger.target_type.value,
                    trigger.target_id,
                    trigger.kind.value,
                    trigger.schedule,
                    1 if trigger.enabled else 0,
                    trigger.next_fire_at,
                    trigger.last_fire_at,
                    _config(trigger),
                    trigger.id,
                ),
            )
            if cursor.rowcount == 0:
                raise NotFoundError(f"Trigger not found: {trigger.id}")
    finally:
        conn.close()
    return trigger


def delete_trigger(trigger_id: str) -> bool:
    conn = schema.ensure_schema()
    try:
        with conn:
            cursor = conn.execute(
                "DELETE FROM agent_os_triggers WHERE id = ?", (str(trigger_id),)
            )
            return cursor.rowcount > 0
    finally:
        conn.close()


def list_triggers(
    *,
    agent_id: str = "",
    target_id: str = "",
    kind: str = "",
    enabled: bool | None = None,
    limit: int = 100,
) -> list[Trigger]:
    conn = schema.ensure_schema()
    try:
        clauses: list[str] = []
        params: list[object] = []
        if target_id:
            clauses.append("target_id = ?")
            params.append(str(target_id))
        if kind:
            clauses.append("kind = ?")
            params.append(str(kind))
        if enabled is not None:
            clauses.append("enabled = ?")
            params.append(1 if enabled else 0)
        sql = "SELECT * FROM agent_os_triggers"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    triggers = [_row(row) for row in rows]
    if agent_id:
        # Trigger targets can be an agent or a goal.  Resolve goal ownership in
        # the service layer; the store filters the direct agent target here.
        triggers = [
            trigger
            for trigger in triggers
            if not (trigger.target_type == TriggerTarget.AGENT and trigger.target_id != agent_id)
        ]
    return triggers


def list_upcoming(limit: int = 20) -> list[Trigger]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT * FROM agent_os_triggers WHERE enabled = 1 AND next_fire_at IS NOT NULL "
            "ORDER BY next_fire_at ASC LIMIT ?",
            (max(1, min(int(limit), 100)),),
        ).fetchall()
    finally:
        conn.close()
    return [_row(row) for row in rows]


def due_triggers(now_iso: str, limit: int = 100) -> list[Trigger]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT * FROM agent_os_triggers "
            "WHERE enabled = 1 AND next_fire_at IS NOT NULL AND next_fire_at <= ? "
            "ORDER BY next_fire_at ASC LIMIT ?",
            (str(now_iso), max(1, min(int(limit), 500))),
        ).fetchall()
    finally:
        conn.close()
    return [_row(row) for row in rows]


def record_fire(
    trigger_id: str,
    scheduled_for: str,
    *,
    task_id: str = "",
    status: str = "fired",
    detail: str = "",
    source: str = "",
) -> bool:
    """Insert a dedupe row.  False means this occurrence already fired."""
    conn = schema.ensure_schema()
    try:
        with conn:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO agent_os_trigger_fires "
                "(trigger_id, scheduled_for, fired_at, task_id, status, detail, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    str(trigger_id),
                    str(scheduled_for),
                    utc_now(),
                    task_id,
                    status,
                    detail,
                    str(source or ""),
                ),
            )
            return cursor.rowcount > 0
    finally:
        conn.close()


def has_fire(trigger_id: str, scheduled_for: str) -> bool:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT 1 FROM agent_os_trigger_fires WHERE trigger_id = ? AND scheduled_for = ?",
            (str(trigger_id), str(scheduled_for)),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def fire_history(trigger_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT * FROM agent_os_trigger_fires WHERE trigger_id = ? "
            "ORDER BY fired_at DESC LIMIT ?",
            (str(trigger_id), max(1, min(int(limit), 200))),
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def new_trigger(
    target_type: TriggerTarget | str,
    target_id: str,
    *,
    kind: TriggerKind | str = TriggerKind.SCHEDULE,
    schedule: str = "",
    template: str = "",
    filter: dict[str, Any] | None = None,
    enabled: bool = True,
    quiet_hours: dict[str, Any] | None = None,
    missed_run_policy: str = "skip",
    next_fire_at: str | None = None,
) -> Trigger:
    return Trigger(
        id=ids.trigger_id(),
        target_type=target_type
        if isinstance(target_type, TriggerTarget)
        else TriggerTarget(str(target_type)),
        target_id=target_id,
        kind=kind if isinstance(kind, TriggerKind) else TriggerKind(str(kind)),
        schedule=schedule,
        template=template,
        filter=dict(filter or {}),
        enabled=enabled,
        quiet_hours=dict(quiet_hours or {}),
        missed_run_policy=missed_run_policy or "skip",
        next_fire_at=next_fire_at,
        created_at=utc_now(),
    )


__all__ = [
    "create_trigger",
    "delete_trigger",
    "due_triggers",
    "fire_history",
    "get_trigger",
    "has_fire",
    "list_triggers",
    "list_upcoming",
    "new_trigger",
    "record_fire",
    "require_trigger",
    "update_trigger",
]
