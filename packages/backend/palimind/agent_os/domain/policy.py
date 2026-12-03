"""Pure policy evaluation for Agent OS.

Evaluation order (most authoritative first):

1. Global hard blocks: spend, delete, protected paths, destructive shell.
2. Agent rules, most specific last-wins.
3. Task/run-scoped approvals granted during this run.
4. Tool default tier (``requires_approval`` or permission mapping).
5. Global action defaults.
6. Autonomy (``act`` may upgrade ask -> allow; ``off`` blocks asks).

Budgets are checked separately before and during a run by
:mod:`palimind.agent_os.services.usage`; policy only decides whether the
action itself is allowed, asked or blocked.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from palimind.agent_os.domain.models import PolicyAction, PolicyDecision

PERMISSION_ACTIONS: dict[str, PolicyAction] = {
    "fs-read": PolicyAction.READ_LOCAL,
    "fs-write": PolicyAction.WRITE_LOCAL,
    "shell": PolicyAction.EXEC_LOCAL,
    "os": PolicyAction.EXEC_LOCAL,
    "input": PolicyAction.DESKTOP_CONTROL,
    "screen": PolicyAction.DESKTOP_OBSERVE,
    "network": PolicyAction.NETWORK_READ,
    "secrets": PolicyAction.EXTERNAL_SEND,
}

DEFAULT_DECISION: dict[PolicyAction, PolicyDecision] = {
    PolicyAction.READ_LOCAL: PolicyDecision.ALLOW,
    PolicyAction.WRITE_LOCAL: PolicyDecision.ASK,
    PolicyAction.EXEC_LOCAL: PolicyDecision.ASK,
    PolicyAction.NETWORK_READ: PolicyDecision.ALLOW,
    PolicyAction.NETWORK_WRITE: PolicyDecision.ASK,
    PolicyAction.EXTERNAL_SEND: PolicyDecision.ASK,
    PolicyAction.SPEND: PolicyDecision.BLOCK,
    PolicyAction.DESKTOP_OBSERVE: PolicyDecision.ALLOW,
    PolicyAction.DESKTOP_CONTROL: PolicyDecision.ASK,
    PolicyAction.DELETE: PolicyDecision.BLOCK,
}

SEVERITY = {PolicyDecision.ALLOW: 0, PolicyDecision.ASK: 1, PolicyDecision.BLOCK: 2}

ACTION_CLASSES = tuple(PolicyAction)

PROTECTED_PATHS = (
    ".ssh",
    ".gnupg",
    ".palimind/secrets",
    "/etc",
    "/usr",
    "/bin",
    "/sbin",
    "/boot",
    "/dev",
    "/proc",
    "/sys",
    "c:\\windows",
    "c:\\program files",
)

DESTRUCTIVE_SHELL = (
    "rm -rf /",
    "rm -rf ~",
    "mkfs",
    "dd if=",
    "shutdown",
    "reboot",
    "sudo ",
    ":(){",
    "chmod -R 777 /",
)


@dataclass
class PolicyEvaluation:
    decision: PolicyDecision
    action_class: PolicyAction
    reason: str
    resource: str = ""
    scope: str = "task"
    evidence: dict[str, Any] = field(default_factory=dict)
    hard_block: bool = False
    rule: dict[str, Any] | None = None

    @property
    def allowed(self) -> bool:
        return self.decision == PolicyDecision.ALLOW

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.value,
            "action_class": self.action_class.value,
            "reason": self.reason,
            "resource": self.resource,
            "scope": self.scope,
            "evidence": dict(self.evidence),
            "hard_block": self.hard_block,
            "rule": dict(self.rule) if self.rule else None,
        }


def args_digest(args: dict[str, Any]) -> str:
    body = json.dumps(args, sort_keys=True, default=str).encode()
    return "sha256:" + hashlib.sha256(body).hexdigest()


def action_classes(
    permissions: tuple[str, ...] | list[str] | None,
    *,
    requires_approval: bool = False,
) -> list[PolicyAction]:
    actions = [PERMISSION_ACTIONS[item] for item in (permissions or ()) if item in PERMISSION_ACTIONS]
    if requires_approval and PolicyAction.WRITE_LOCAL not in actions:
        actions.append(PolicyAction.WRITE_LOCAL)
    return actions or [PolicyAction.READ_LOCAL]


def primary_action(actions: list[PolicyAction]) -> PolicyAction:
    return max(actions, key=lambda item: SEVERITY[DEFAULT_DECISION.get(item, PolicyDecision.ASK)])


def _tool_override(tool_name: str) -> PolicyAction | None:
    name = str(tool_name or "").lower()
    if "delete" in name or "remove" in name:
        return PolicyAction.DELETE
    if "send_email" in name or "send_message" in name or name in ("email", "send"):
        return PolicyAction.EXTERNAL_SEND
    if "spend" in name or "payment" in name or "purchase" in name:
        return PolicyAction.SPEND
    return None


def resource_for(tool_name: str, args: dict[str, Any]) -> str:
    name = str(tool_name or "").lower()
    if "shell" in name or "python" in name:
        return str(args.get("command") or args.get("code") or args.get("script") or "")
    if "write" in name or "edit" in name or "patch" in name or "replace" in name:
        return str(args.get("path") or args.get("file") or "")
    if "delete" in name or "remove" in name:
        return str(args.get("path") or args.get("file") or "")
    if "send" in name or "email" in name or "message" in name:
        target = args.get("to") or args.get("recipient") or args.get("recipients") or ""
        if isinstance(target, (list, tuple)):
            return ",".join(str(item) for item in target)
        return str(target)
    if "desktop" in name or "browser" in name:
        return str(args.get("action") or args.get("url") or "")
    return str(args.get("path") or args.get("url") or "")


def _path_block(resource: str, workspace: Path | None) -> str | None:
    if not resource:
        return None
    try:
        path = Path(resource).expanduser()
        resolved = path.resolve(strict=False)
    except (OSError, ValueError):
        return None
    text = str(resolved).lower()
    for protected in PROTECTED_PATHS:
        if protected in text:
            return f"{resource} is a protected path"
    if workspace is not None:
        try:
            resolved.relative_to(workspace.resolve(strict=False))
        except ValueError:
            if path.is_absolute():
                return f"{resource} is outside the agent workspace"
    return None


def hard_block(
    action: PolicyAction,
    *,
    tool_name: str,
    resource: str,
    args: dict[str, Any],
    workspace: Path | None = None,
) -> str | None:
    if action in (PolicyAction.SPEND, PolicyAction.DELETE):
        return f"{action.value} is blocked by a global policy"
    if action in (
        PolicyAction.READ_LOCAL,
        PolicyAction.WRITE_LOCAL,
        PolicyAction.EXEC_LOCAL,
    ):
        path_reason = _path_block(resource, workspace)
        if path_reason:
            return path_reason
    if action is PolicyAction.EXEC_LOCAL:
        command = str(args.get("command") or args.get("code") or "").lower()
        for pattern in DESTRUCTIVE_SHELL:
            if pattern in command:
                return f"destructive command detected ({pattern.strip()})"
    return None


def _rule_matches(rule: dict[str, Any], action: PolicyAction, resource: str, tool_name: str) -> bool:
    try:
        if PolicyAction(str(rule.get("action_class") or "")) != action:
            return False
    except ValueError:
        return False
    pattern = str(rule.get("resource_pattern") or "")
    if pattern and not fnmatch.fnmatch(resource, pattern):
        return False
    tool_pattern = str(rule.get("tool_pattern") or "")
    if tool_pattern and not fnmatch.fnmatch(tool_name, tool_pattern):
        return False
    raw_conditions = rule.get("conditions")
    conditions: dict[str, Any] = raw_conditions if isinstance(raw_conditions, dict) else {}
    amount = conditions.get("max_amount")
    if amount is not None:
        try:
            if float(conditions.get("amount") or 0) > float(amount):
                return False
        except (TypeError, ValueError):
            pass
    return True


def rule_decision(
    rules: list[dict[str, Any]],
    action: PolicyAction,
    resource: str,
    tool_name: str,
) -> tuple[PolicyDecision | None, dict[str, Any] | None]:
    """Most specific matching rule wins; later rules win ties."""
    match: PolicyDecision | None = None
    matched_rule: dict[str, Any] | None = None
    for raw in rules:
        if not isinstance(raw, dict) or not _rule_matches(raw, action, resource, tool_name):
            continue
        try:
            match = PolicyDecision(str(raw.get("decision") or ""))
        except ValueError:
            continue
        matched_rule = raw
    return match, matched_rule


def evaluate_action(
    *,
    permissions: tuple[str, ...] | list[str] | None,
    requires_approval: bool,
    rules: list[dict[str, Any]] | None,
    autonomy: str,
    tool_name: str,
    args: dict[str, Any] | None = None,
    workspace: Path | None = None,
    allow_actions: set[str] | None = None,
) -> PolicyEvaluation:
    arguments = dict(args or {})
    actions = action_classes(permissions, requires_approval=requires_approval)
    action = primary_action(actions)
    override_action = _tool_override(tool_name)
    if override_action is not None and SEVERITY[DEFAULT_DECISION[override_action]] >= SEVERITY[
        DEFAULT_DECISION.get(action, PolicyDecision.ASK)
    ]:
        action = override_action
    resource = resource_for(tool_name, arguments)
    evidence = {"tool": tool_name, "args": arguments}

    blocked = hard_block(
        action, tool_name=tool_name, resource=resource, args=arguments, workspace=workspace
    )
    if blocked:
        return PolicyEvaluation(
            decision=PolicyDecision.BLOCK,
            action_class=action,
            reason=blocked,
            resource=resource,
            evidence=evidence,
            hard_block=True,
        )

    override, matched_rule = rule_decision(rules or [], action, resource, tool_name)
    if override is not None:
        return PolicyEvaluation(
            decision=override,
            action_class=action,
            reason=f"agent rule: {action.value} is {override.value}",
            resource=resource,
            scope=str((matched_rule or {}).get("scope") or "agent"),
            evidence=evidence,
            rule=matched_rule,
        )

    if allow_actions and action.value in allow_actions:
        return PolicyEvaluation(
            decision=PolicyDecision.ALLOW,
            action_class=action,
            reason=f"{action.value} allowed for this task",
            resource=resource,
            scope="task",
            evidence=evidence,
        )

    decision = DEFAULT_DECISION.get(action, PolicyDecision.ASK)
    reason = f"{action.value} is {decision.value} by default"
    if requires_approval and decision is PolicyDecision.ALLOW:
        decision = PolicyDecision.ASK
        reason = f"{tool_name} requires approval"

    mode = str(autonomy or "ask").lower()
    if decision is PolicyDecision.ASK and mode in ("act", "high"):
        decision = PolicyDecision.ALLOW
        reason = f"{action.value} allowed by autonomy '{mode}'"
    elif decision is PolicyDecision.ASK and mode in ("off",):
        decision = PolicyDecision.BLOCK
        reason = f"{action.value} blocked because autonomy is off"

    return PolicyEvaluation(
        decision=decision,
        action_class=action,
        reason=reason,
        resource=resource,
        scope="task",
        evidence=evidence,
    )
