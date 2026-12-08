"""Threads and chat messages."""

from __future__ import annotations

import json
import sqlite3

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import NotFoundError
from palimind.agent_os.domain.models import Message, Thread, ThreadKind, utc_now
from palimind.agent_os.store import schema


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads(value: str, fallback: object) -> object:
    try:
        parsed = json.loads(value or "null")
    except (TypeError, json.JSONDecodeError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def _thread(row: sqlite3.Row) -> Thread:
    return Thread(
        id=row["id"],
        agent_id=row["agent_id"],
        group_id=row["group_id"] or "",
        kind=ThreadKind(row["kind"]),
        provider_session_id=row["provider_session_id"] or "",
        title=row["title"] or "",
        status=row["status"] or "active",
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _message(row: sqlite3.Row) -> Message:
    return Message(
        id=row["id"],
        thread_id=row["thread_id"],
        author_kind=row["author_kind"],
        author_id=row["author_id"],
        role=row["role"],
        content=row["content"],
        attachments=_loads(row["attachments"], []),  # type: ignore[arg-type]
        task_id=row["task_id"] or "",
        reply_to=row["reply_to"] or "",
        reactions=_loads(row["reactions"], []),  # type: ignore[arg-type]
        created_at=row["created_at"],
        edited_at=row["edited_at"],
        deleted_at=row["deleted_at"],
    )


def create_thread(
    agent_id: str,
    *,
    title: str = "",
    kind: ThreadKind | str = ThreadKind.CHAT,
    group_id: str = "",
) -> Thread:
    now = utc_now()
    thread = Thread(
        id=ids.thread_id(),
        agent_id=agent_id,
        group_id=group_id,
        kind=ThreadKind(str(kind)) if not isinstance(kind, ThreadKind) else kind,
        title=title,
        created_at=now,
        updated_at=now,
    )
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO agent_os_threads
                    (id, agent_id, group_id, kind, provider_session_id, title,
                     status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    thread.id,
                    thread.agent_id,
                    thread.group_id,
                    thread.kind.value,
                    thread.provider_session_id,
                    thread.title,
                    thread.status,
                    thread.created_at,
                    thread.updated_at,
                ),
            )
    finally:
        conn.close()
    return thread


def get_thread(thread_id: str) -> Thread | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_threads WHERE id = ?", (str(thread_id),)
        ).fetchone()
    finally:
        conn.close()
    return _thread(row) if row is not None else None


def require_thread(thread_id: str) -> Thread:
    thread = get_thread(thread_id)
    if thread is None:
        raise NotFoundError(f"Thread not found: {thread_id}")
    return thread


def list_threads(agent_id: str, *, limit: int = 50) -> list[Thread]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT * FROM agent_os_threads WHERE agent_id = ? AND status != 'deleted' "
            "ORDER BY updated_at DESC LIMIT ?",
            (str(agent_id), max(1, min(int(limit), 200))),
        ).fetchall()
    finally:
        conn.close()
    return [_thread(row) for row in rows]


def latest_thread(agent_id: str, *, kind: ThreadKind | str | None = None) -> Thread | None:
    """Newest thread for an agent, optionally restricted to one kind.

    Chat uses this with ``kind=ThreadKind.CHAT`` so scheduled task or routine
    threads can never take over the agent's single conversation.
    """
    conn = schema.ensure_schema()
    try:
        sql = "SELECT * FROM agent_os_threads WHERE agent_id = ? AND status != 'deleted'"
        params: list[object] = [str(agent_id)]
        if kind is not None:
            sql += " AND kind = ?"
            params.append(str(kind))
        sql += " ORDER BY updated_at DESC LIMIT 1"
        row = conn.execute(sql, params).fetchone()
    finally:
        conn.close()
    return _thread(row) if row is not None else None


def ensure_thread(
    agent_id: str, thread_id: str = "", *, kind: ThreadKind | str | None = None
) -> Thread:
    if thread_id:
        thread = get_thread(thread_id)
        if thread is None:
            raise NotFoundError(f"Thread not found: {thread_id}")
        return thread
    latest = latest_thread(agent_id, kind=kind)
    if latest is not None:
        return latest
    return create_thread(
        agent_id,
        kind=kind if kind is not None else ThreadKind.CHAT,
    )


def touch_thread(thread_id: str, *, title: str | None = None) -> None:
    conn = schema.ensure_schema()
    try:
        with conn:
            if title is None:
                conn.execute(
                    "UPDATE agent_os_threads SET updated_at = ? WHERE id = ?",
                    (utc_now(), str(thread_id)),
                )
            else:
                conn.execute(
                    "UPDATE agent_os_threads SET updated_at = ?, title = ? WHERE id = ?",
                    (utc_now(), title, str(thread_id)),
                )
    finally:
        conn.close()


def set_provider_session(thread_id: str, session_id: str) -> None:
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "UPDATE agent_os_threads SET provider_session_id = ?, updated_at = ? WHERE id = ?",
                (str(session_id), utc_now(), str(thread_id)),
            )
    finally:
        conn.close()


def append_message(message: Message) -> Message:
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO agent_os_messages
                    (id, thread_id, author_kind, author_id, role, content,
                     attachments, task_id, reply_to, reactions, created_at,
                     edited_at, deleted_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message.id,
                    message.thread_id,
                    message.author_kind,
                    message.author_id,
                    message.role,
                    message.content,
                    _json(message.attachments),
                    message.task_id or None,
                    message.reply_to or None,
                    _json(message.reactions),
                    message.created_at,
                    message.edited_at,
                    message.deleted_at,
                ),
            )
            conn.execute(
                "UPDATE agent_os_threads SET updated_at = ? WHERE id = ?",
                (message.created_at, message.thread_id),
            )
    finally:
        conn.close()
    return message


def get_message(message_id: str) -> Message | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_messages WHERE id = ?", (str(message_id),)
        ).fetchone()
    finally:
        conn.close()
    return _message(row) if row is not None else None


def _clean_emoji(emoji: str) -> str:
    text = str(emoji or "").strip()
    if not text or len(text) > 32 or "\n" in text or "\r" in text:
        raise ValueError("emoji is required and must be a single short value")
    return text


def react_to_message(
    message_id: str,
    emoji: str,
    *,
    actor_kind: str = "user",
    actor_id: str = "",
) -> Message | None:
    """Add one actor's reaction to a message; duplicates are idempotent."""
    text = _clean_emoji(emoji)
    actor_kind = str(actor_kind or "user").strip()[:32] or "user"
    actor_id = str(actor_id or "").strip()[:128]
    conn = schema.ensure_schema()
    try:
        with conn:
            row = conn.execute(
                "SELECT reactions, deleted_at FROM agent_os_messages WHERE id = ?",
                (str(message_id),),
            ).fetchone()
            if row is None or row["deleted_at"]:
                return None
            reactions = _loads(row["reactions"], [])
            exists = any(
                str(item.get("emoji")) == text
                and str(item.get("actor_kind")) == actor_kind
                and str(item.get("actor_id")) == actor_id
                for item in reactions
                if isinstance(item, dict)
            )
            if not exists:
                reactions.append(
                    {
                        "emoji": text,
                        "actor_kind": actor_kind,
                        "actor_id": actor_id,
                        "created_at": utc_now(),
                    }
                )
                conn.execute(
                    "UPDATE agent_os_messages SET reactions = ? WHERE id = ?",
                    (_json(reactions), str(message_id)),
                )
    finally:
        conn.close()
    return get_message(message_id)


def remove_reaction(
    message_id: str,
    emoji: str,
    *,
    actor_kind: str = "user",
    actor_id: str = "",
) -> Message | None:
    """Remove one actor's reaction; a missing reaction is a no-op."""
    text = _clean_emoji(emoji)
    actor_kind = str(actor_kind or "user").strip()[:32] or "user"
    actor_id = str(actor_id or "").strip()[:128]
    conn = schema.ensure_schema()
    try:
        with conn:
            row = conn.execute(
                "SELECT reactions, deleted_at FROM agent_os_messages WHERE id = ?",
                (str(message_id),),
            ).fetchone()
            if row is None or row["deleted_at"]:
                return None
            reactions = [
                item
                for item in _loads(row["reactions"], [])
                if not (
                    isinstance(item, dict)
                    and str(item.get("emoji")) == text
                    and str(item.get("actor_kind")) == actor_kind
                    and str(item.get("actor_id")) == actor_id
                )
            ]
            conn.execute(
                "UPDATE agent_os_messages SET reactions = ? WHERE id = ?",
                (_json(reactions), str(message_id)),
            )
    finally:
        conn.close()
    return get_message(message_id)


def list_messages(thread_id: str, *, limit: int = 200, before: str = "") -> list[Message]:
    """Newest *limit* messages in chronological order, optionally before an id."""
    conn = schema.ensure_schema()
    try:
        params: list[object] = [str(thread_id)]
        sql = "SELECT * FROM agent_os_messages WHERE thread_id = ? AND deleted_at IS NULL"
        if before:
            row = conn.execute(
                "SELECT created_at FROM agent_os_messages WHERE id = ?", (str(before),)
            ).fetchone()
            if row is not None:
                sql += " AND created_at < ?"
                params.append(row["created_at"])
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 1000)))
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [_message(row) for row in reversed(rows)]


def latest_message(thread_id: str) -> Message | None:
    messages = list_messages(thread_id, limit=1)
    return messages[0] if messages else None


def count_messages(thread_id: str) -> int:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM agent_os_messages WHERE thread_id = ? AND deleted_at IS NULL",
            (str(thread_id),),
        ).fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()
