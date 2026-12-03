"""Policy rules and the append-only decision audit."""

from __future__ import annotations

import json
from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.models import PolicyAction, PolicyDecision, utc_now
from palimind.agent_os.store import schema


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _loads(value: str, fallback: object) -> object:
    try:
        parsed = json.loads(value or "null")
    except (TypeError, json.JSONDecodeError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def list_rules(agent_id: str) -> list[dict[str, Any]]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT * FROM agent_os_policy_rules WHERE agent_id = ? ORDER BY created_at ASC",
            (str(agent_id),),
        ).fetchall()
    finally:
        conn.close()
    return [
        {
            "id": row["id"],
            "agent_id": row["agent_id"],
            "action_class": row["action_class"],
            "resource_pattern": row["resource_pattern"],
            "decision": row["decision"],
            "scope": row["scope"],
            "conditions": _loads(row["conditions"], {}),
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def add_rule(
    agent_id: str,
    *,
    action_class: str,
    decision: str,
    resource_pattern: str = "",
    scope: str = "agent",
    conditions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    action = PolicyAction(str(action_class))
    policy = PolicyDecision(str(decision))
    rule_id = ids.policy_id()
    rule = {
        "id": rule_id,
        "agent_id": agent_id,
        "action_class": action.value,
        "resource_pattern": resource_pattern,
        "decision": policy.value,
        "scope": scope,
        "conditions": dict(conditions or {}),
        "created_at": utc_now(),
    }
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_policy_rules "
                "(id, agent_id, action_class, resource_pattern, decision, scope, conditions, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    rule["id"],
                    rule["agent_id"],
                    rule["action_class"],
                    rule["resource_pattern"],
                    rule["decision"],
                    rule["scope"],
                    _json(rule["conditions"]),
                    rule["created_at"],
                ),
            )
    finally:
        conn.close()
    return rule


def delete_rule(rule_id: str) -> bool:
    conn = schema.ensure_schema()
    try:
        with conn:
            cursor = conn.execute(
                "DELETE FROM agent_os_policy_rules WHERE id = ?", (str(rule_id),)
            )
            return cursor.rowcount > 0
    finally:
        conn.close()


def append_audit(
    *,
    agent_id: str,
    run_id: str = "",
    task_id: str = "",
    tool: str,
    args_digest: str,
    action_class: str,
    decision: str,
    scope: str = "task",
    user_decision: str = "",
    reason: str = "",
) -> dict[str, Any]:
    row = {
        "id": ids.new_id("event"),
        "agent_id": agent_id,
        "run_id": run_id,
        "task_id": task_id,
        "tool": tool,
        "args_digest": args_digest,
        "action_class": action_class,
        "decision": decision,
        "scope": scope,
        "user_decision": user_decision,
        "reason": reason,
        "created_at": utc_now(),
    }
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                "INSERT INTO agent_os_policy_audit "
                "(id, agent_id, run_id, task_id, tool, args_digest, action_class, "
                " decision, scope, user_decision, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"],
                    row["agent_id"],
                    row["run_id"],
                    row["task_id"],
                    row["tool"],
                    row["args_digest"],
                    row["action_class"],
                    row["decision"],
                    row["scope"],
                    row["user_decision"],
                    row["reason"],
                    row["created_at"],
                ),
            )
    finally:
        conn.close()
    return row


def list_audit(agent_id: str = "", *, limit: int = 100) -> list[dict[str, Any]]:
    conn = schema.ensure_schema()
    try:
        if agent_id:
            rows = conn.execute(
                "SELECT * FROM agent_os_policy_audit WHERE agent_id = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (str(agent_id), max(1, min(int(limit), 500))),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM agent_os_policy_audit ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 500)),),
            ).fetchall()
    finally:
        conn.close()
    return [dict(row) for row in rows]


def audit_counts(agent_id: str) -> dict[str, int]:
    conn = schema.ensure_schema()
    try:
        rows = conn.execute(
            "SELECT decision, COUNT(*) AS n FROM agent_os_policy_audit "
            "WHERE agent_id = ? GROUP BY decision",
            (str(agent_id),),
        ).fetchall()
    finally:
        conn.close()
    return {str(row["decision"]): int(row["n"]) for row in rows}


__all__ = [
    "add_rule",
    "append_audit",
    "audit_counts",
    "delete_rule",
    "list_audit",
    "list_rules",
]
