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
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from palimind.agent_os.domain.models import Agent
from palimind.agent_os.domain.policy import (
    PERMISSION_ACTIONS,
    PolicyEvaluation,
    evaluate_action,
)

ToolDecision = PolicyEvaluation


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
        out.append(
            {
                "name": name,
                "description": getattr(tool, "description", "") or "",
                "permissions": permissions,
                "action_classes": sorted(
                    {PERMISSION_ACTIONS[p].value for p in permissions if p in PERMISSION_ACTIONS}
                ),
                "tier": int(getattr(tool, "tier", 1) or 1),
                "requires_approval": bool(getattr(tool, "requires_approval", False)),
            }
        )
    return out


def evaluate(
    agent: Agent,
    tool: Any,
    arguments: dict[str, Any] | None = None,
    *,
    rules: list[dict[str, Any]] | None = None,
    allow_actions: set[str] | None = None,
    workspace: Path | None = None,
) -> ToolDecision:
    """Fail-closed decision for one tool call."""
    return evaluate_action(
        permissions=tuple(getattr(tool, "permissions", ()) or ()),
        requires_approval=bool(getattr(tool, "requires_approval", False)),
        rules=rules if rules is not None else list(agent.policy.rules),
        autonomy=str(agent.policy.autonomy or "ask"),
        tool_name=str(getattr(tool, "name", "") or ""),
        args=arguments,
        workspace=workspace,
        allow_actions=allow_actions,
    )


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
        *,
        rules: list[dict[str, Any]] | None = None,
        allow_actions: set[str] | None = None,
        workspace: Path | None = None,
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
        decision = evaluate(
            agent,
            tool,
            dict(arguments or {}),
            rules=rules,
            allow_actions=allow_actions,
            workspace=workspace,
        )
        return tool, decision, ""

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
