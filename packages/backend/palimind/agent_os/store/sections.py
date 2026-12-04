"""Sidebar sections for Agent OS v2.

The table already existed in the v2 schema but was unused; this module keeps
the flat section list and the agent assignment in one place.
"""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import NotFoundError, ValidationError
from palimind.agent_os.domain.models import utc_now
from palimind.agent_os.store import schema


def list_sections() -> list[dict[str, Any]]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT * FROM agent_os_agent_sections ORDER BY sort_order ASC, name COLLATE NOCASE ASC"
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def get_section(section_id: str) -> dict[str, Any] | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_agent_sections WHERE id = ?", (str(section_id),)
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row is not None else None


def create_section(name: str, *, sort_order: int = 0) -> dict[str, Any]:
    label = str(name or "").strip()
    if not label:
        raise ValidationError("Section name is required")
    section_id = ids.section_id()
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_agent_sections (id, name, sort_order, created_at) "
                "VALUES (?, ?, ?, ?)",
                (section_id, label[:80], int(sort_order or 0), utc_now()),
            )
    finally:
        conn.close()
    return get_section(section_id) or {"id": section_id, "name": label}


def rename_section(section_id: str, name: str) -> dict[str, Any]:
    label = str(name or "").strip()
    if not label:
        raise ValidationError("Section name is required")
    if get_section(section_id) is None:
        raise NotFoundError(f"Section not found: {section_id}")
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "UPDATE agent_os_agent_sections SET name = ? WHERE id = ?",
                (label[:80], str(section_id)),
            )
    finally:
        conn.close()
    return get_section(section_id) or {"id": section_id, "name": label}


def delete_section(section_id: str) -> dict[str, Any]:
    conn = schema.ensure_schema()
    try:
        with conn:
            cur = conn.execute(
                "DELETE FROM agent_os_agent_sections WHERE id = ?", (str(section_id),)
            )
    finally:
        conn.close()
    return {"deleted": cur.rowcount > 0, "section_id": section_id}


__all__ = [
    "create_section",
    "delete_section",
    "get_section",
    "list_sections",
    "rename_section",
]
