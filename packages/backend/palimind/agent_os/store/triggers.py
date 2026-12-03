"""Read models for triggers.

The trigger engine lands in Week 5; the Control Room already reads the table
so upcoming work appears as soon as triggers exist.
"""

from __future__ import annotations

import json
import sqlite3

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.models import (
    Trigger,
    TriggerKind,
    TriggerTarget,
    utc_now,
)
from palimind.agent_os.store import schema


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


def create_trigger(
    target_type: TriggerTarget | str,
    target_id: str,
    *,
    kind: TriggerKind | str = TriggerKind.SCHEDULE,
    schedule: str = "",
    template: str = "",
    next_fire_at: str | None = None,
) -> Trigger:
    trigger = Trigger(
        id=ids.trigger_id(),
        target_type=target_type
        if isinstance(target_type, TriggerTarget)
        else TriggerTarget(str(target_type)),
        target_id=target_id,
        kind=kind if isinstance(kind, TriggerKind) else TriggerKind(str(kind)),
        schedule=schedule,
        template=template,
        next_fire_at=next_fire_at,
        created_at=utc_now(),
    )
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
                    json.dumps(trigger.to_dict(), ensure_ascii=False, default=str),
                    trigger.created_at,
                ),
            )
    finally:
        conn.close()
    return trigger
