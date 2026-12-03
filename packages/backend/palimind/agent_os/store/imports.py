"""Idempotency markers for the legacy importer."""

from __future__ import annotations

from palimind.agent_os.domain.models import utc_now
from palimind.agent_os.store import schema


def is_imported(source: str, legacy_key: str) -> bool:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT 1 FROM agent_os_imports WHERE source = ? AND legacy_key = ?",
            (str(source), str(legacy_key)),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def mark_imported(source: str, legacy_key: str, target_id: str = "") -> None:
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT OR REPLACE INTO agent_os_imports(source, legacy_key, target_id, created_at) "
                "VALUES (?, ?, ?, ?)",
                (str(source), str(legacy_key), str(target_id), utc_now()),
            )
    finally:
        conn.close()


def count_imported(source: str = "") -> int:
    conn = schema.ensure_schema()
    try:
        if source:
            row = conn.execute(
                "SELECT COUNT(*) FROM agent_os_imports WHERE source = ?", (str(source),)
            ).fetchone()
        else:
            row = conn.execute("SELECT COUNT(*) FROM agent_os_imports").fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()


__all__ = ["count_imported", "is_imported", "mark_imported"]
