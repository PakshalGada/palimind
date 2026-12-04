"""Durable agent definitions."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from palimind.agent_os.domain.errors import ConflictError, NotFoundError
from palimind.agent_os.domain.models import Agent, AgentStatus, utc_now
from palimind.agent_os.store import schema

_COLUMNS = (
    "id",
    "name",
    "display_name",
    "role",
    "description",
    "status",
    "avatar",
    "charter",
    "model",
    "capabilities",
    "policy",
    "workspace",
    "memory_scope",
    "created_at",
    "updated_at",
    "archived_at",
    "schema_version",
)


def _config(agent: Agent) -> str:
    data = agent.to_dict()
    for key in ("id", "name", "display_name", "role", "description", "status"):
        data.pop(key, None)
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _row_to_agent(row: sqlite3.Row) -> Agent:
    try:
        config = json.loads(row["config"] or "{}")
    except (TypeError, json.JSONDecodeError):
        config = {}
    if not isinstance(config, dict):
        config = {}
    config.update(
        {
            "id": row["id"],
            "name": row["name"],
            "display_name": row["display_name"],
            "role": row["role"],
            "description": row["description"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "archived_at": row["archived_at"],
            "schema_version": row["schema_version"],
        }
    )
    return Agent.from_dict(config)


def create_agent(agent: Agent) -> Agent:
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO agent_os_agents
                    (id, name, display_name, role, description, status, config,
                     created_at, updated_at, archived_at, schema_version)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    agent.id,
                    agent.name,
                    agent.display_name,
                    agent.role,
                    agent.description,
                    agent.status.value,
                    _config(agent),
                    agent.created_at,
                    agent.updated_at,
                    agent.archived_at,
                    agent.schema_version,
                ),
            )
    except sqlite3.IntegrityError as exc:
        if "UNIQUE" in str(exc).upper():
            raise ConflictError(f"An agent named '{agent.name}' already exists") from exc
        raise ConflictError(str(exc)) from exc
    finally:
        conn.close()
    return agent


def get_agent(agent_id: str) -> Agent | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_agents WHERE id = ?", (str(agent_id),)
        ).fetchone()
    finally:
        conn.close()
    return _row_to_agent(row) if row is not None else None


def get_agent_by_name(name: str) -> Agent | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute(
            "SELECT * FROM agent_os_agents WHERE name = ?", (str(name),)
        ).fetchone()
    finally:
        conn.close()
    return _row_to_agent(row) if row is not None else None


def list_agents(
    *, include_archived: bool = False, include_hidden: bool = False
) -> list[Agent]:
    conn = schema.ensure_schema()
    try:
        sql = "SELECT * FROM agent_os_agents"
        params: tuple[Any, ...] = ()
        if not include_archived:
            sql += " WHERE archived_at IS NULL"
        sql += " ORDER BY name COLLATE NOCASE ASC"
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    agents = [_row_to_agent(row) for row in rows]
    if include_hidden:
        return agents
    return [agent for agent in agents if not agent.hidden_at]


def update_agent(agent: Agent) -> Agent:
    agent.updated_at = utc_now()
    conn = schema.ensure_schema()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE agent_os_agents
                   SET name = ?, display_name = ?, role = ?, description = ?,
                       status = ?, config = ?, updated_at = ?, archived_at = ?,
                       schema_version = ?
                 WHERE id = ?
                """,
                (
                    agent.name,
                    agent.display_name,
                    agent.role,
                    agent.description,
                    agent.status.value,
                    _config(agent),
                    agent.updated_at,
                    agent.archived_at,
                    agent.schema_version,
                    agent.id,
                ),
            )
            if cursor.rowcount == 0:
                raise NotFoundError(f"Agent not found: {agent.id}")
    except sqlite3.IntegrityError as exc:
        if "UNIQUE" in str(exc).upper():
            raise ConflictError(f"An agent named '{agent.name}' already exists") from exc
        raise ConflictError(str(exc)) from exc
    finally:
        conn.close()
    return agent


def set_status(agent_id: str, status: AgentStatus | str) -> Agent | None:
    agent = get_agent(agent_id)
    if agent is None:
        return None
    agent.status = status if isinstance(status, AgentStatus) else AgentStatus(str(status))
    return update_agent(agent)


def archive_agent(agent_id: str) -> Agent:
    agent = get_agent(agent_id)
    if agent is None:
        raise NotFoundError(f"Agent not found: {agent_id}")
    agent.status = AgentStatus.DISABLED
    agent.archived_at = utc_now()
    return update_agent(agent)


def restore_agent(agent_id: str) -> Agent:
    agent = get_agent(agent_id)
    if agent is None:
        raise NotFoundError(f"Agent not found: {agent_id}")
    agent.archived_at = None
    if agent.status == AgentStatus.DISABLED:
        agent.status = AgentStatus.IDLE
    return update_agent(agent)


def delete_agent(agent_id: str) -> bool:
    conn = schema.ensure_schema()
    try:
        with conn:
            cursor = conn.execute("DELETE FROM agent_os_agents WHERE id = ?", (str(agent_id),))
            return cursor.rowcount > 0
    finally:
        conn.close()


def count_agents(*, include_archived: bool = False) -> int:
    conn = schema.ensure_schema()
    try:
        sql = "SELECT COUNT(*) FROM agent_os_agents"
        if not include_archived:
            sql += " WHERE archived_at IS NULL"
        row = conn.execute(sql).fetchone()
        return int(row[0]) if row else 0
    finally:
        conn.close()
