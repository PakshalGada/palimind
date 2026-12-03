"""Tool boundary for the Agent OS engine.

Agent OS reuses the typed tool registry, the sandbox and every existing tool
implementation.  This module adds three things the engine needs:

* a capability filter derived from the agent definition;
* Ollama/OpenAI-compatible JSON schemas for those tools;
* an explicit, fail-closed decision before a tool runs.

Week 4 replaces :func:`evaluate` with the full policy engine.  Until a human
approval surface exists, a risky tool with autonomy ``ask`` is denied with a
model-readable reason rather than silently executed.
"""

from __future__ import annotations

import asyncio
import fnmatch
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from palimind.agent_os.domain.models import Agent, PolicyAction, PolicyDecision

# Permission -> action class.  A tool can request several; the strictest
# decision wins.
_PERMISSION_ACTIONS: dict[str, PolicyAction] = {
    "fs-read": PolicyAction.READ_LOCAL,
    "fs-write": PolicyAction.WRITE_LOCAL,
    "shell": PolicyAction.EXEC_LOCAL,
    "os": PolicyAction.EXEC_LOCAL,
    "input": PolicyAction.DESKTOP_CONTROL,
    "screen": PolicyAction.DESKTOP_OBSERVE,
    "network": PolicyAction.NETWORK_READ,
    "secrets": PolicyAction.EXTERNAL_SEND,
}

_DEFAULT_DECISION: dict[PolicyAction, PolicyDecision] = {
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

_SEVERITY = {PolicyDecision.ALLOW: 0, PolicyDecision.ASK: 1, PolicyDecision.BLOCK: 2}


@dataclass
class ToolDecision:
    decision: PolicyDecision
    action_class: PolicyAction
    reason: str
    resource: str = ""

    @property
    def allowed(self) -> bool:
        return self.decision == PolicyDecision.ALLOW

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision.value,
            "action_class": self.action_class.value,
            "reason": self.reason,
            "resource": self.resource,
        }


@dataclass
class ToolExecution:
    name: str
    ok: bool
    output: str = ""
    error: str = ""
    decision: ToolDecision | None = None
    duration_ms: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "output": self.output,
            "error": self.error,
            "decision": self.decision.to_dict() if self.decision else None,
            "duration_ms": self.duration_ms,
            "metadata": dict(self.metadata),
        }


def _registry() -> dict[str, Any]:
    from palimind.agents.tools import get_registry

    return get_registry()


def _pack_tools(pack: str) -> list[str]:
    from palimind.agents.catalog import resolve_tool_pack

    return resolve_tool_pack(pack)


def allowed_tool_names(agent: Agent, registry: dict[str, Any] | None = None) -> list[str]:
    """Return the agent's visible tools, in stable order.

    ``auto`` grants every registered tool (approvals still gate risky ones).
    ``custom`` grants only ``capabilities.tools``.  Named packs grant their
    bundle plus any explicit tools.
    """
    registry = registry if registry is not None else _registry()
    packs = [str(pack or "").strip() for pack in agent.capabilities.tool_packs if pack]
    explicit = [str(name) for name in agent.capabilities.tools if name]

    if "auto" in packs:
        names = set(registry)
    elif not packs:
        names = set()
    else:
        names = set()
        for pack in packs:
            names.update(_pack_tools(pack))
    names.update(explicit)
    return sorted(name for name in names if name in registry)


def tool_schemas(agent: Agent) -> list[dict[str, Any]]:
    """JSON schemas in the native function-calling format."""
    from palimind.agents.tools.base import parameters_to_schema

    registry = _registry()
    schemas: list[dict[str, Any]] = []
    for name in allowed_tool_names(agent, registry):
        tool = registry[name]
        try:
            spec = tool.spec()
            parameters = spec.to_schema()
            description = spec.description or tool.description
        except Exception:  # noqa: BLE001 - a malformed tool must not hide the rest
            parameters = parameters_to_schema(getattr(tool, "parameters", {}))
            description = getattr(tool, "description", "") or name
        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": parameters,
                },
            }
        )
    # ``ask_user`` is a virtual tool: it is not in the registry because it
    # suspends the run and waits for a human rather than running a capability.
    if not any(item["function"]["name"] == "ask_user" for item in schemas):
        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": "ask_user",
                    "description": (
                        "Ask the user one short question when a decision blocks you. "
                        "The run waits in the inbox until they answer."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "question": {"type": "string", "description": "One short question"},
                            "options": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Optional concrete choices",
                            },
                        },
                        "required": ["question"],
                    },
                },
            }
        )
    return schemas


def tool_inventory(agent: Agent) -> list[dict[str, Any]]:
    registry = _registry()
    out: list[dict[str, Any]] = []
    for name in allowed_tool_names(agent, registry):
        tool = registry[name]
        permissions = list(getattr(tool, "permissions", ()) or ())
        actions = sorted({_PERMISSION_ACTIONS[p].value for p in permissions if p in _PERMISSION_ACTIONS})
        out.append(
            {
                "name": name,
                "description": getattr(tool, "description", "") or "",
                "permissions": permissions,
                "action_classes": actions,
                "tier": int(getattr(tool, "tier", 1) or 1),
                "requires_approval": bool(getattr(tool, "requires_approval", False)),
            }
        )
    return out


def _action_classes(tool: Any) -> list[PolicyAction]:
    permissions = list(getattr(tool, "permissions", ()) or ())
    actions = [_PERMISSION_ACTIONS[p] for p in permissions if p in _PERMISSION_ACTIONS]
    if bool(getattr(tool, "requires_approval", False)) and PolicyAction.WRITE_LOCAL not in actions:
        actions.append(PolicyAction.WRITE_LOCAL)
    return actions or [PolicyAction.READ_LOCAL]


def _rule_decision(agent: Agent, action: PolicyAction, resource: str) -> PolicyDecision | None:
    """First matching inline rule, most specific last-wins semantics."""
    match: PolicyDecision | None = None
    for raw in agent.policy.rules:
        try:
            rule_action = PolicyAction(str(raw.get("action_class") or ""))
        except ValueError:
            continue
        if rule_action != action:
            continue
        pattern = str(raw.get("resource_pattern") or "")
        if pattern and not fnmatch.fnmatch(resource, pattern):
            continue
        try:
            match = PolicyDecision(str(raw.get("decision") or ""))
        except ValueError:
            continue
    return match


def evaluate(agent: Agent, tool: Any, arguments: dict[str, Any] | None = None) -> ToolDecision:
    """Fail-closed decision for one tool call."""
    resource = str((arguments or {}).get("path") or (arguments or {}).get("url") or "")
    actions = _action_classes(tool)
    # Strictest action class decides the run-level permission.
    action = max(actions, key=lambda item: _SEVERITY[_DEFAULT_DECISION.get(item, PolicyDecision.ASK)])
    decision = _DEFAULT_DECISION.get(action, PolicyDecision.ASK)
    reason = f"{action.value} is {decision.value} by default"

    override = _rule_decision(agent, action, resource)
    if override is not None:
        decision = override
        reason = f"agent rule: {action.value} is {decision.value}"

    autonomy = str(agent.policy.autonomy or "ask").lower()
    if decision == PolicyDecision.ASK and autonomy in ("act", "high"):
        decision = PolicyDecision.ALLOW
        reason = f"{action.value} allowed by autonomy '{autonomy}'"
    elif decision == PolicyDecision.ASK and autonomy in ("off",):
        decision = PolicyDecision.BLOCK
        reason = f"{action.value} blocked because autonomy is off"

    return ToolDecision(decision=decision, action_class=action, reason=reason, resource=resource)


def workspace_root(agent: Agent) -> Path:
    raw = str(agent.workspace.dir or "").strip()
    path = (
        Path(raw).expanduser()
        if raw
        else Path.home() / ".palimind" / "agent_workspaces" / agent.id
    )
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return path


class ToolExecutor:
    """Execute registry tools with capability filtering and a fail-closed gate."""

    def __init__(self, *, registry: dict[str, Any] | None = None) -> None:
        self._registry = registry

    def registry(self) -> dict[str, Any]:
        return self._registry if self._registry is not None else _registry()

    def prepare(
        self,
        agent: Agent,
        name: str,
        arguments: dict[str, Any] | None = None,
    ) -> tuple[Any | None, ToolDecision | None, str]:
        """Resolve a tool and evaluate it without executing.

        Returns ``(tool, decision, error)``.  ``error`` is a model-readable
        message when the tool is unknown or not enabled.
        """
        registry = self.registry()
        if name not in allowed_tool_names(agent, registry):
            return None, None, f"Tool '{name}' is not enabled for this agent."
        tool = registry.get(name)
        if tool is None:
            return None, None, f"Unknown tool: {name}"
        return tool, evaluate(agent, tool, dict(arguments or {})), ""

    async def execute(
        self,
        agent: Agent,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        run_id: str = "",
        thread_id: str = "",
    ) -> ToolExecution:
        tool, decision, error = self.prepare(agent, name, arguments)
        if error:
            return ToolExecution(name=name, ok=False, error=error)
        assert tool is not None and decision is not None
        if not decision.allowed:
            return ToolExecution(
                name=name,
                ok=False,
                error=(
                    f"Blocked by policy: {decision.reason}. "
                    f"Ask the user to allow {decision.action_class.value} first."
                ),
                decision=decision,
            )
        return await self.execute_prepared(
            agent,
            tool,
            name,
            arguments,
            decision=decision,
            run_id=run_id,
            thread_id=thread_id,
        )

    async def execute_prepared(
        self,
        agent: Agent,
        tool: Any,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        decision: ToolDecision | None = None,
        run_id: str = "",
        thread_id: str = "",
    ) -> ToolExecution:
        args = dict(arguments or {})
        from palimind.agents.tools.base import ToolContext

        root = workspace_root(agent)
        ctx = ToolContext(workspace_root=root)
        # The registry's tools read the legacy MoE context for their sandbox
        # root, write/desktop grants and run identity. Agent OS must set it in
        # the current task's context; otherwise file and shell tools would run
        # without the agent workspace.
        try:
            from palimind.llm.mixture_of_expert.tools import set_tool_context

            desktop = "desktop" in agent.capabilities.tool_packs
            set_tool_context(
                root,
                chat_model=agent.model.model,
                agent_id=agent.id,
                session_id=thread_id,
                run_id=run_id,
                write_access=True,
                desktop_access=desktop,
                desktop_control=desktop and agent.policy.autonomy in ("act", "high"),
                allow_network=False,
            )
        except Exception:  # noqa: BLE001 - context propagation is best-effort
            pass
        started = time.monotonic()
        try:
            timeout = float(getattr(tool, "timeout_s", 30) or 30) + 5.0
            result = await asyncio.wait_for(tool.run(ctx, **args), timeout=timeout)
        except TimeoutError:
            return ToolExecution(
                name=name, ok=False, error="Tool timed out", decision=decision
            )
        except Exception as exc:  # noqa: BLE001 - tools must never crash a run
            return ToolExecution(
                name=name, ok=False, error=str(exc), decision=decision
            )
        elapsed = int((time.monotonic() - started) * 1000)
        output = str(getattr(result, "output", "") or "")
        error = str(getattr(result, "error", "") or "")
        return ToolExecution(
            name=name,
            ok=bool(getattr(result, "ok", not error)),
            output=output,
            error=error,
            decision=decision,
            duration_ms=elapsed,
        )
