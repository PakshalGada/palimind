"""Durable desk state and the action log."""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.models import utc_now
from palimind.agent_os.store import schema


def get_state(agent_id: str) -> dict[str, Any]:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_desk_state WHERE agent_id = ?", (str(agent_id),)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return {
            "agent_id": agent_id,
            "state": "idle",
            "takeover": "agent",
            "detail": "",
            "updated_at": "",
        }
    return dict(row)


def set_state(agent_id: str, *, state: str, takeover: str, detail: str = "") -> dict[str, Any]:
    now = utc_now()
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_desk_state(agent_id, state, takeover, detail, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(agent_id) DO UPDATE SET state=excluded.state, "
                "takeover=excluded.takeover, detail=excluded.detail, updated_at=excluded.updated_at",
                (str(agent_id), state, takeover, detail, now),
            )
    finally:
        conn.close()
    return {
        "agent_id": agent_id,
        "state": state,
        "takeover": takeover,
        "detail": detail,
        "updated_at": now,
    }


def add_action(
    agent_id: str,
    *,
    run_id: str = "",
    kind: str = "desk",
    action: str = "",
    target: str = "",
    detail: str = "",
    screenshot: str = "",
) -> dict[str, Any]:
    row = {
        "id": ids.new_id("event"),
        "agent_id": agent_id,
        "run_id": run_id,
        "kind": kind,
        "action": action,
        "target": target,
        "detail": detail,
        "screenshot": screenshot,
        "created_at": utc_now(),
    }
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_desk_actions "
                "(id, agent_id, run_id, kind, action, target, detail, screenshot, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"],
                    row["agent_id"],
                    row["run_id"],
                    row["kind"],
                    row["action"],
                    row["target"],
                    row["detail"],
                    row["screenshot"],
                    row["created_at"],
                ),
            )
    finally:
        conn.close()
    return row


def list_actions(agent_id: str, *, limit: int = 100, after_id: str = "") -> list[dict[str, Any]]:
    conn = schema.ensure_schema()
    try:
        if after_id:
            row = conn.execute(
                "SELECT created_at FROM agent_os_desk_actions WHERE id = ?", (after_id,)
            ).fetchone()
            created_at = row["created_at"] if row is not None else ""
            rows = conn.execute(
                "SELECT * FROM agent_os_desk_actions WHERE agent_id = ? AND created_at > ? "
                "ORDER BY created_at ASC LIMIT ?",
                (str(agent_id), created_at, max(1, min(int(limit), 500))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agent_os_desk_actions WHERE agent_id = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (str(agent_id), max(1, min(int(limit), 500))),
            ).fetchall()
    finally:
        conn.close()
    items = [dict(row) for row in rows]
    return items if after_id else list(reversed(items))


def last_frame(agent_id: str) -> str:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT screenshot FROM agent_os_desk_actions WHERE agent_id = ? AND screenshot != '' "
            "ORDER BY created_at DESC LIMIT 1",
            (str(agent_id),),
        ).fetchone()
    finally:
        conn.close()
    return str(row["screenshot"]) if row is not None else ""


__all__ = ["add_action", "get_state", "last_frame", "list_actions", "set_state"]
