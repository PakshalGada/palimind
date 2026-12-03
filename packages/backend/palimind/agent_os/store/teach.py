"""Teach recordings and drafts."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import NotFoundError
from palimind.agent_os.domain.models import utc_now
from palimind.agent_os.store import schema


def _row(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    for key in ("actions", "draft"):
        try:
            parsed = json.loads(data.get(key) or "null")
        except (TypeError, json.JSONDecodeError):
            parsed = None
        data[key] = parsed if isinstance(parsed, (list, dict)) else ([] if key == "actions" else {})
    return data


def create_session(agent_id: str, *, title: str = "") -> dict[str, Any]:
    now = utc_now()
    session = {
        "id": ids.new_id("teach"),
        "agent_id": agent_id,
        "title": title,
        "status": "recording",
        "actions": [],
        "draft": {},
        "skill_id": "",
        "created_at": now,
        "updated_at": now,
    }
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_teach_sessions "
                "(id, agent_id, title, status, actions, draft, skill_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    session["id"],
                    session["agent_id"],
                    session["title"],
                    session["status"],
                    "[]",
                    "{}",
                    "",
                    session["created_at"],
                    session["updated_at"],
                ),
            )
    finally:
        conn.close()
    return session


def get_session(session_id: str) -> dict[str, Any] | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_teach_sessions WHERE id = ?", (str(session_id),)
        ).fetchone()
    finally:
        conn.close()
    return _row(row) if row is not None else None


def require_session(session_id: str) -> dict[str, Any]:
    session = get_session(session_id)
    if session is None:
        raise NotFoundError(f"Teach session not found: {session_id}")
    return session


def active_recording(agent_id: str) -> dict[str, Any] | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_teach_sessions WHERE agent_id = ? AND status = 'recording' "
            "ORDER BY created_at DESC LIMIT 1",
            (str(agent_id),),
        ).fetchone()
    finally:
        conn.close()
    return _row(row) if row is not None else None


def append_action(session_id: str, action: dict[str, Any]) -> dict[str, Any]:
    session = require_session(session_id)
    actions = list(session.get("actions") or [])
    actions.append(dict(action))
    return update_session(session_id, actions=actions)


def update_session(
    session_id: str,
    *,
    status: str | None = None,
    actions: list[dict[str, Any]] | None = None,
    draft: dict[str, Any] | None = None,
    skill_id: str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    session = require_session(session_id)
    if status is not None:
        session["status"] = status
    if actions is not None:
        session["actions"] = actions
    if draft is not None:
        session["draft"] = draft
    if skill_id is not None:
        session["skill_id"] = skill_id
    if title is not None:
        session["title"] = title
    session["updated_at"] = utc_now()
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "UPDATE agent_os_teach_sessions SET title=?, status=?, actions=?, draft=?, "
                "skill_id=?, updated_at=? WHERE id=?",
                (
                    session["title"],
                    session["status"],
                    json.dumps(session["actions"], ensure_ascii=False, default=str),
                    json.dumps(session["draft"], ensure_ascii=False, default=str),
                    session["skill_id"],
                    session["updated_at"],
                    session_id,
                ),
            )
    finally:
        conn.close()
    return session


def list_sessions(agent_id: str = "", *, limit: int = 100) -> list[dict[str, Any]]:
    conn = schema.ensure_schema()
    try:
        if agent_id:
            rows = conn.execute(
                "SELECT * FROM agent_os_teach_sessions WHERE agent_id = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (str(agent_id), max(1, min(int(limit), 200))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agent_os_teach_sessions ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
    finally:
        conn.close()
    return [_row(row) for row in rows]


def delete_session(session_id: str) -> bool:
    conn = schema.ensure_schema()
    try:
        with conn:
            cursor = conn.execute(
                "DELETE FROM agent_os_teach_sessions WHERE id = ?", (str(session_id),)
            )
            return cursor.rowcount > 0
    finally:
        conn.close()


__all__ = [
    "active_recording",
    "append_action",
    "create_session",
    "delete_session",
    "get_session",
    "list_sessions",
    "require_session",
    "update_session",
]
