"""Policy use-cases: effective rules, the settings matrix and audit."""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain.models import (
    Agent,
    PolicyAction,
    PolicyDecision,
    utc_now,
)
from palimind.agent_os.domain.policy import (
    ACTION_CLASSES,
    DEFAULT_DECISION,
    args_digest,
    rule_decision,
)
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import policy as policy_store


def rules_for_agent(agent: Agent) -> list[dict[str, Any]]:
    """Inline rules first, then table rules; later rules win ties."""
    inline = [dict(item) for item in agent.policy.rules if isinstance(item, dict)]
    stored = policy_store.list_rules(agent.id)
    return [*inline, *stored]


def matrix(agent: Agent) -> list[dict[str, Any]]:
    rules = rules_for_agent(agent)
    out: list[dict[str, Any]] = []
    for action in ACTION_CLASSES:
        decision, rule = rule_decision(rules, action, "", "")
        if rule is None:
            # Ignore pattern-specific rules when showing the coarse matrix.
            general = [
                item
                for item in rules
                if str(item.get("action_class") or "") == action.value
                and not str(item.get("resource_pattern") or "")
                and not str(item.get("tool_pattern") or "")
            ]
            if general:
                try:
                    decision = PolicyDecision(str(general[-1].get("decision") or ""))
                except ValueError:
                    decision = None
        out.append(
            {
                "action_class": action.value,
                "decision": (decision or DEFAULT_DECISION[action]).value,
                "default": DEFAULT_DECISION[action].value,
                "scope": str((rule or {}).get("scope") or "agent"),
            }
        )
    return out


def set_matrix(agent: Agent, entries: list[dict[str, Any]]) -> Agent:
    """Replace the coarse per-action rules while keeping pattern rules."""
    keep = [
        dict(item)
        for item in agent.policy.rules
        if isinstance(item, dict)
        and (str(item.get("resource_pattern") or "") or str(item.get("tool_pattern") or ""))
    ]
    for entry in entries:
        try:
            action = PolicyAction(str(entry.get("action_class") or ""))
            decision = PolicyDecision(str(entry.get("decision") or ""))
        except ValueError:
            continue
        keep.append(
            {
                "action_class": action.value,
                "decision": decision.value,
                "scope": str(entry.get("scope") or "agent"),
                "resource_pattern": "",
                "tool_pattern": "",
                "created_at": utc_now(),
            }
        )
    agent.policy.rules = keep
    return agent_store.update_agent(agent)


def set_policy(agent: Agent, payload: dict[str, Any]) -> Agent:
    if "autonomy" in payload:
        value = str(payload.get("autonomy") or "ask").lower()
        agent.policy.autonomy = value if value in ("ask", "act", "off") else "ask"
    if "budgets" in payload and isinstance(payload.get("budgets"), dict):
        agent.policy.budgets = dict(payload["budgets"])
    if "quiet_hours" in payload and isinstance(payload.get("quiet_hours"), dict):
        agent.policy.quiet_hours = dict(payload["quiet_hours"])
    if "max_concurrent" in payload:
        try:
            agent.policy.max_concurrent = max(1, min(int(payload.get("max_concurrent") or 1), 8))
        except (TypeError, ValueError):
            agent.policy.max_concurrent = 1
    if isinstance(payload.get("matrix"), list):
        return set_matrix(agent, payload["matrix"])
    return agent_store.update_agent(agent)


def add_rule(agent: Agent, payload: dict[str, Any]) -> dict[str, Any]:
    return policy_store.add_rule(
        agent.id,
        action_class=str(payload.get("action_class") or ""),
        decision=str(payload.get("decision") or ""),
        resource_pattern=str(payload.get("resource_pattern") or ""),
        scope=str(payload.get("scope") or "agent"),
        conditions=dict(payload.get("conditions") or {}),
    )


def audit_decision(
    agent: Agent,
    *,
    run_id: str,
    task_id: str,
    tool: str,
    arguments: dict[str, Any],
    decision: Any,
    user_decision: str = "",
) -> dict[str, Any]:
    return policy_store.append_audit(
        agent_id=agent.id,
        run_id=run_id,
        task_id=task_id,
        tool=tool,
        args_digest=args_digest(arguments),
        action_class=decision.action_class.value,
        decision=decision.decision.value,
        scope=decision.scope,
        user_decision=user_decision,
        reason=decision.reason,
    )


def settings(agent: Agent) -> dict[str, Any]:
    return {
        "agent_id": agent.id,
        "autonomy": agent.policy.autonomy,
        "matrix": matrix(agent),
        "rules": rules_for_agent(agent),
        "budgets": agent.policy.budgets,
        "quiet_hours": agent.policy.quiet_hours,
        "max_concurrent": agent.policy.max_concurrent,
        "audit": policy_store.list_audit(agent.id, limit=50),
        "audit_counts": policy_store.audit_counts(agent.id),
    }


__all__ = [
    "add_rule",
    "audit_decision",
    "matrix",
    "rules_for_agent",
    "set_matrix",
    "set_policy",
    "settings",
]
