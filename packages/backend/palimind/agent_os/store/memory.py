"""Structured agent memory and the learned-item confirmation queue."""

from __future__ import annotations

import sqlite3
from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import NotFoundError
from palimind.agent_os.domain.models import MemoryItem, MemoryScope, MemoryType, utc_now
from palimind.agent_os.store import schema


def _row(row: sqlite3.Row) -> MemoryItem:
    keys = row.keys()
    return MemoryItem(
        id=row["id"],
        agent_id=row["agent_id"],
        scope=MemoryScope(row["scope"]),
        type=MemoryType(row["type"]),
        content=row["content"],
        source=row["source"] or "",
        confidence=float(row["confidence"] or 0.5),
        status=(row["status"] if "status" in keys else "confirmed") or "confirmed",
        last_used_at=row["last_used_at"],
        expires_at=row["expires_at"],
        created_at=row["created_at"],
    )


def create_memory(
    agent_id: str,
    content: str,
    *,
    scope: MemoryScope | str = MemoryScope.AGENT,
    type: MemoryType | str = MemoryType.FACT,
    source: str = "",
    confidence: float = 0.7,
    status: str = "confirmed",
) -> MemoryItem:
    item = MemoryItem(
        id=ids.memory_id(),
        agent_id=agent_id,
        content=str(content).strip(),
        scope=scope if isinstance(scope, MemoryScope) else MemoryScope(str(scope)),
        type=type if isinstance(type, MemoryType) else MemoryType(str(type)),
        source=source,
        confidence=max(0.0, min(float(confidence), 1.0)),
        status=str(status or "confirmed"),
    )
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO agent_os_memory
                    (id, agent_id, scope, type, content, source, confidence,
                     status, last_used_at, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.id,
                    item.agent_id,
                    item.scope.value,
                    item.type.value,
                    item.content,
                    item.source,
                    item.confidence,
                    item.status,
                    item.last_used_at,
                    item.expires_at,
                    item.created_at,
                ),
            )
    finally:
        conn.close()
    return item


def get_memory(memory_id: str) -> MemoryItem | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_memory WHERE id = ?", (str(memory_id),)
        ).fetchone()
    finally:
        conn.close()
    return _row(row) if row is not None else None


def require_memory(memory_id: str) -> MemoryItem:
    item = get_memory(memory_id)
    if item is None:
        raise NotFoundError(f"Memory not found: {memory_id}")
    return item


def list_memory(
    agent_id: str,
    *,
    limit: int = 100,
    status: str = "",
    scope: str = "",
    type: str = "",
) -> list[MemoryItem]:
    conn = schema.ensure_schema()
    try:
        clauses = ["agent_id = ?"]
        params: list[object] = [str(agent_id)]
        if status:
            clauses.append("status = ?")
            params.append(status)
        if scope:
            clauses.append("scope = ?")
            params.append(scope)
        if type:
            clauses.append("type = ?")
            params.append(type)
        rows = conn.execute(
            "SELECT * FROM agent_os_memory WHERE " + " AND ".join(clauses) +
            " ORDER BY created_at DESC LIMIT ?",
            (*params, max(1, min(int(limit), 500))),
        ).fetchall()
    finally:
        conn.close()
    return [_row(row) for row in rows]


def update_memory(
    memory_id: str,
    *,
    content: str | None = None,
    scope: str | None = None,
    type: str | None = None,
    status: str | None = None,
    confidence: float | None = None,
) -> MemoryItem:
    item = require_memory(memory_id)
    if content is not None:
        item.content = str(content).strip()
    if scope is not None:
        item.scope = MemoryScope(str(scope))
    if type is not None:
        item.type = MemoryType(str(type))
    if status is not None:
        item.status = str(status)
    if confidence is not None:
        item.confidence = max(0.0, min(float(confidence), 1.0))
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "UPDATE agent_os_memory SET scope=?, type=?, content=?, confidence=?, "
                "status=?, last_used_at=? WHERE id=?",
                (
                    item.scope.value,
                    item.type.value,
                    item.content,
                    item.confidence,
                    item.status,
                    item.last_used_at,
                    memory_id,
                ),
            )
    finally:
        conn.close()
    return item


def mark_used(memory_id: str) -> MemoryItem:
    item = require_memory(memory_id)
    item.last_used_at = utc_now()
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "UPDATE agent_os_memory SET last_used_at=? WHERE id=?",
                (item.last_used_at, memory_id),
            )
    finally:
        conn.close()
    return item


def delete_memory(memory_id: str) -> bool:
    conn = schema.ensure_schema()
    try:
        with conn:
            cursor = conn.execute(
                "DELETE FROM agent_os_memory WHERE id = ?", (str(memory_id),)
            )
            return cursor.rowcount > 0
    finally:
        conn.close()


def consolidate(agent_id: str) -> dict[str, Any]:
    """Drop exact duplicates, keeping the oldest confirmed item."""
    items = list_memory(agent_id, limit=500)
    seen: set[tuple[str, str, str]] = set()
    removed = 0
    for item in sorted(items, key=lambda entry: (entry.created_at, entry.id)):
        key = (item.scope.value, item.type.value, item.content.strip().lower())
        if key in seen:
            if delete_memory(item.id):
                removed += 1
        else:
            seen.add(key)
    return {"removed": removed, "remaining": len(seen)}


__all__ = [
    "consolidate",
    "create_memory",
    "delete_memory",
    "get_memory",
    "list_memory",
    "mark_used",
    "require_memory",
    "update_memory",
]
