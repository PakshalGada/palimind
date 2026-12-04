"""Related-record cleanup for a deleted Agent OS agent.

SQLite foreign keys cascade agents -> goals/tasks/runs/threads/messages/memory
and group membership, but many tables reference agents by plain text id and
would otherwise keep orphan rows.  This module removes those explicitly and
returns counts for tests and diagnostics.
"""

from __future__ import annotations

import json
from typing import Any

from palimind.agent_os.store import schema


def _ids(conn: Any, sql: str, args: tuple[Any, ...]) -> list[str]:
    return [str(row[0]) for row in conn.execute(sql, args).fetchall()]


def _placeholders(values: list[str]) -> str:
    return ",".join("?" for _ in values)


def purge_agent_records(agent_id: str) -> dict[str, int]:
    """Remove every Agent OS row tied to *agent_id*, including the agent.

    Runs in one transaction on the Agent OS state database.  Shared-data
    tables and browser profile rows live in other stores and are cleaned by
    the service layer.
    """
    agent_id = str(agent_id or "").strip()
    if not agent_id:
        return {}
    conn = schema.ensure_schema()
    counts: dict[str, int] = {}
    try:
        with conn:
            goal_ids = _ids(
                conn, "SELECT id FROM agent_os_goals WHERE agent_id = ?", (agent_id,)
            )
            trigger_ids = _ids(
                conn,
                "SELECT id FROM agent_os_triggers "
                "WHERE target_type = 'agent' AND target_id = ?",
                (agent_id,),
            )
            if goal_ids:
                trigger_ids += _ids(
                    conn,
                    "SELECT id FROM agent_os_triggers "
                    f"WHERE target_type = 'goal' AND target_id IN ({_placeholders(goal_ids)})",
                    tuple(goal_ids),
                )
            if trigger_ids:
                marks = _placeholders(trigger_ids)
                counts["trigger_fires"] = conn.execute(
                    f"DELETE FROM agent_os_trigger_fires WHERE trigger_id IN ({marks})",
                    trigger_ids,
                ).rowcount
                counts["webhook_receipts"] = conn.execute(
                    f"DELETE FROM agent_os_webhook_receipts WHERE route_id IN ({marks})",
                    trigger_ids,
                ).rowcount
                counts["routine_flows"] = conn.execute(
                    f"DELETE FROM agent_os_routine_flows WHERE routine_id IN ({marks})",
                    trigger_ids,
                ).rowcount
            counts["routine_flows_target"] = conn.execute(
                "DELETE FROM agent_os_routine_flows WHERE target_agent_id = ?",
                (agent_id,),
            ).rowcount
            if trigger_ids:
                counts["triggers"] = conn.execute(
                    f"DELETE FROM agent_os_triggers WHERE id IN ({_placeholders(trigger_ids)})",
                    trigger_ids,
                ).rowcount

            delivery_ids = _ids(
                conn,
                "SELECT id FROM agent_os_deliveries WHERE agent_id = ?",
                (agent_id,),
            )
            if delivery_ids:
                marks = _placeholders(delivery_ids)
                counts["delivery_meta"] = conn.execute(
                    f"DELETE FROM agent_os_delivery_meta WHERE delivery_id IN ({marks})",
                    delivery_ids,
                ).rowcount
            counts["delivery_meta_parent"] = conn.execute(
                "DELETE FROM agent_os_delivery_meta WHERE parent_agent_id = ?",
                (agent_id,),
            ).rowcount
            counts["deliveries"] = conn.execute(
                "DELETE FROM agent_os_deliveries WHERE agent_id = ?", (agent_id,)
            ).rowcount
            counts["delivery_batches"] = conn.execute(
                "DELETE FROM agent_os_delivery_batches WHERE parent_agent_id = ?",
                (agent_id,),
            ).rowcount

            for table, column in (
                ("agent_os_waits", "agent_id"),
                ("agent_os_desk_state", "agent_id"),
                ("agent_os_desk_actions", "agent_id"),
                ("agent_os_teach_sessions", "agent_id"),
                ("agent_os_policy_audit", "agent_id"),
                ("agent_os_group_reads", "member_id"),
                ("agent_os_imports", "target_id"),
            ):
                counts[table] = conn.execute(
                    f"DELETE FROM {table} WHERE {column} = ?", (agent_id,)
                ).rowcount
            counts["subagents"] = conn.execute(
                "DELETE FROM agent_os_subagents "
                "WHERE parent_agent_id = ? OR child_agent_id = ?",
                (agent_id, agent_id),
            ).rowcount

            for row in conn.execute(
                "SELECT id, members, lead_agent_id FROM agent_os_groups "
                "WHERE lead_agent_id = ? OR instr(members, ?) > 0",
                (agent_id, agent_id),
            ).fetchall():
                try:
                    members = [
                        item
                        for item in json.loads(row["members"] or "[]")
                        if str(item.get("agent_id") or "") != agent_id
                    ]
                except (TypeError, ValueError):
                    members = []
                lead = str(row["lead_agent_id"] or "")
                if lead == agent_id:
                    lead = str((members[0] or {}).get("agent_id") or "") if members else ""
                conn.execute(
                    "UPDATE agent_os_groups SET members = ?, lead_agent_id = ? WHERE id = ?",
                    (json.dumps(members, ensure_ascii=False), lead or None, row["id"]),
                )
                counts["groups"] = counts.get("groups", 0) + 1

            counts["agents"] = conn.execute(
                "DELETE FROM agent_os_agents WHERE id = ?", (agent_id,)
            ).rowcount
    finally:
        conn.close()
    return counts


__all__ = ["purge_agent_records"]
