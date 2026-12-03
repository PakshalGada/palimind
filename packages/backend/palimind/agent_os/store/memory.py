"""Structured agent memory.

Phase 3 uses this for the preference-learning hook on outcome approvals.  The
full memory editor and retrieval integration land in Week 7.
"""

from __future__ import annotations

import sqlite3

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.models import MemoryItem, MemoryScope, MemoryType
from palimind.agent_os.store import schema


def _row(row: sqlite3.Row) -> MemoryItem:
    return MemoryItem(
        id=row["id"],
        agent_id=row["agent_id"],
        scope=MemoryScope(row["scope"]),
        type=MemoryType(row["type"]),
        content=row["content"],
        source=row["source"] or "",
        confidence=float(row["confidence"] or 0.5),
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
) -> MemoryItem:
    item = MemoryItem(
        id=ids.memory_id(),
        agent_id=agent_id,
        content=str(content).strip(),
        scope=scope if isinstance(scope, MemoryScope) else MemoryScope(str(scope)),
        type=type if isinstance(type, MemoryType) else MemoryType(str(type)),
        source=source,
        confidence=max(0.0, min(float(confidence), 1.0)),
    )
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO agent_os_memory
                    (id, agent_id, scope, type, content, source, confidence,
                     last_used_at, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.id,
                    item.agent_id,
                    item.scope.value,
                    item.type.value,
                    item.content,
                    item.source,
                    item.confidence,
                    item.last_used_at,
                    item.expires_at,
                    item.created_at,
                ),
            )
    finally:
        conn.close()
    return item


def list_memory(agent_id: str, *, limit: int = 100) -> list[MemoryItem]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT * FROM agent_os_memory WHERE agent_id = ? "
            "ORDER BY created_at DESC LIMIT ?",
            (str(agent_id), max(1, min(int(limit), 500))),
        ).fetchall()
    finally:
        conn.close()
    return [_row(row) for row in rows]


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


__all__ = ["create_memory", "delete_memory", "list_memory"]
