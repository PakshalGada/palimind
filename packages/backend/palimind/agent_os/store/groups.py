"""Groups (teams and channels), members, shared messages and tasks."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import NotFoundError, ValidationError
from palimind.agent_os.domain.models import Group, GroupKind, Message, ThreadKind, utc_now
from palimind.agent_os.store import schema
from palimind.agent_os.store import threads as thread_store


def _row(row: sqlite3.Row) -> Group:
    try:
        data = json.loads(row["memory"] or "{}")
    except (TypeError, json.JSONDecodeError):
        data = {}
    return Group(
        id=row["id"],
        kind=GroupKind(row["kind"]),
        name=row["name"],
        purpose=row["purpose"] or "",
        lead_agent_id=row["lead_agent_id"] or "",
        members=[],
        status=row["status"] or "active",
        memory=data if isinstance(data, dict) else {},
        created_at=row["created_at"],
    )


def ensure_member_table(conn: sqlite3.Connection, group_id: str, members: list[dict[str, Any]]) -> None:
    for member in members:
        agent_id = str(member.get("agent_id") or member.get("id") or "")
        if not agent_id:
            continue
        conn.execute(
            "INSERT OR REPLACE INTO agent_os_group_members(group_id, agent_id, role, joined_at) "
            "VALUES (?, ?, ?, ?)",
            (group_id, agent_id, str(member.get("role") or "member"), utc_now()),
        )


def create_group(group: Group) -> Group:
    if not group.name.strip():
        raise ValidationError("Group name is required")
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_groups "
                "(id, kind, name, purpose, lead_agent_id, members, status, memory, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    group.id,
                    group.kind.value,
                    group.name,
                    group.purpose,
                    group.lead_agent_id or None,
                    json.dumps(group.members, ensure_ascii=False, default=str),
                    group.status,
                    json.dumps(group.memory, ensure_ascii=False, default=str),
                    group.created_at,
                ),
            )
            ensure_member_table(conn, group.id, group.members)
    finally:
        conn.close()
    return group


def get_group(group_id: str) -> Group | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_groups WHERE id = ?", (str(group_id),)
        ).fetchone()
        members = conn.execute(
            "SELECT agent_id, role, joined_at FROM agent_os_group_members WHERE group_id = ? "
            "ORDER BY joined_at ASC",
            (str(group_id),),
        ).fetchall()
    finally:
        conn.close()
    if row is None:
        return None
    group = _row(row)
    group.members = [dict(item) for item in members]
    return group


def require_group(group_id: str) -> Group:
    group = get_group(group_id)
    if group is None:
        raise NotFoundError(f"Group not found: {group_id}")
    return group


def list_groups(*, kind: str = "", status: str = "active") -> list[Group]:
    conn = schema.ensure_schema()
    try:
        clauses: list[str] = []
        params: list[object] = []
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if status:
            clauses.append("status = ?")
            params.append(status)
        sql = "SELECT id FROM agent_os_groups"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC"
        ids_ = [row["id"] for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()
    return [group for group_id in ids_ if (group := get_group(group_id)) is not None]


def update_group(group: Group) -> Group:
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "UPDATE agent_os_groups SET kind=?, name=?, purpose=?, lead_agent_id=?, "
                "members=?, status=?, memory=? WHERE id=?",
                (
                    group.kind.value,
                    group.name,
                    group.purpose,
                    group.lead_agent_id or None,
                    json.dumps(group.members, ensure_ascii=False, default=str),
                    group.status,
                    json.dumps(group.memory, ensure_ascii=False, default=str),
                    group.id,
                ),
            )
            conn.execute(
                "DELETE FROM agent_os_group_members WHERE group_id = ?", (group.id,)
            )
            ensure_member_table(conn, group.id, group.members)
    finally:
        conn.close()
    return group


def delete_group(group_id: str) -> bool:
    conn = schema.ensure_schema()
    try:
        with conn:
            cursor = conn.execute(
                "DELETE FROM agent_os_groups WHERE id = ?", (str(group_id),)
            )
            return cursor.rowcount > 0
    finally:
        conn.close()


def add_member(group_id: str, agent_id: str, *, role: str = "member") -> Group:
    group = require_group(group_id)
    if not any(str(item.get("agent_id")) == agent_id for item in group.members):
        group.members.append({"agent_id": agent_id, "role": role, "joined_at": utc_now()})
        if not group.lead_agent_id:
            group.lead_agent_id = agent_id
            group.members[-1]["role"] = "lead"
    return update_group(group)


def remove_member(group_id: str, agent_id: str) -> Group:
    group = require_group(group_id)
    group.members = [
        item for item in group.members if str(item.get("agent_id")) != agent_id
    ]
    if group.lead_agent_id == agent_id:
        group.lead_agent_id = str((group.members[0] or {}).get("agent_id") or "") if group.members else ""
    return update_group(group)


def ensure_group_thread(group: Group) -> Any:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT id FROM agent_os_threads WHERE group_id = ? AND status != 'deleted' "
            "ORDER BY created_at ASC LIMIT 1",
            (group.id,),
        ).fetchone()
    finally:
        conn.close()
    if row is not None:
        return thread_store.get_thread(str(row["id"]))
    lead = group.lead_agent_id or (
        str((group.members[0] or {}).get("agent_id") or "") if group.members else ""
    )
    if not lead:
        raise ValidationError("Add at least one member before posting in this group")
    return thread_store.create_thread(
        lead, title=group.name, kind=ThreadKind.CHANNEL, group_id=group.id
    )


def post_message(
    group: Group,
    *,
    author_kind: str,
    author_id: str,
    content: str,
    task_id: str = "",
) -> Message:
    thread = ensure_group_thread(group)
    message = Message(
        id=ids.message_id(),
        thread_id=thread.id,
        author_kind=author_kind,
        author_id=author_id,
        role="user" if author_kind == "user" else "assistant",
        content=str(content or "").strip(),
        task_id=task_id,
    )
    return thread_store.append_message(message)


def list_messages(group: Group, *, limit: int = 100) -> list[Message]:
    try:
        thread = ensure_group_thread(group)
    except ValidationError:
        return []
    return thread_store.list_messages(thread.id, limit=limit)


def get_read_position(group_id: str, member_id: str) -> dict[str, Any] | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_group_reads WHERE group_id = ? AND member_id = ?",
            (str(group_id), str(member_id)),
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row is not None else None


def set_read_position(group_id: str, member_id: str, last_message_id: str) -> dict[str, Any]:
    conn = schema.ensure_schema()
    now = utc_now()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO agent_os_group_reads
                    (group_id, member_id, last_message_id, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(group_id, member_id) DO UPDATE SET
                    last_message_id = excluded.last_message_id,
                    updated_at = excluded.updated_at
                """,
                (str(group_id), str(member_id), str(last_message_id or ""), now),
            )
    finally:
        conn.close()
    return {
        "group_id": str(group_id),
        "member_id": str(member_id),
        "last_message_id": str(last_message_id or ""),
        "updated_at": now,
    }


def list_read_positions(group_id: str) -> list[dict[str, Any]]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT * FROM agent_os_group_reads WHERE group_id = ? ORDER BY member_id",
            (str(group_id),),
        ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def get_receipt(operation_id: str) -> dict[str, Any] | None:
    if not str(operation_id or "").strip():
        return None
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_group_receipts WHERE operation_id = ?",
            (str(operation_id),),
        ).fetchone()
    finally:
        conn.close()
    return dict(row) if row is not None else None


def put_receipt(
    operation_id: str,
    *,
    group_id: str,
    actor_id: str,
    kind: str,
    result_id: str,
) -> None:
    if not str(operation_id or "").strip():
        return
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO agent_os_group_receipts
                    (operation_id, group_id, actor_id, kind, result_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(operation_id),
                    str(group_id),
                    str(actor_id),
                    str(kind),
                    str(result_id),
                    utc_now(),
                ),
            )
    finally:
        conn.close()


def new_group(
    *,
    kind: GroupKind | str,
    name: str,
    purpose: str = "",
    lead_agent_id: str = "",
    members: list[dict[str, Any]] | None = None,
) -> Group:
    return Group(
        id=ids.group_id(),
        kind=kind if isinstance(kind, GroupKind) else GroupKind(str(kind)),
        name=name,
        purpose=purpose,
        lead_agent_id=lead_agent_id,
        members=list(members or []),
        created_at=utc_now(),
    )


__all__ = [
    "add_member",
    "create_group",
    "delete_group",
    "ensure_group_thread",
    "get_group",
    "list_groups",
    "list_messages",
    "new_group",
    "post_message",
    "remove_member",
    "require_group",
    "update_group",
]
