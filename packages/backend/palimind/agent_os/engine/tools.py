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
import os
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

_VIRTUAL_NAMES: frozenset[str] = frozenset(
    {"await_event", "list_waits", "close_wait"}
)

_TEAM_TOOLS: tuple[str, ...] = (
    "list_agents_compact",
    "read_agent",
    "send_message",
    "start_task",
    "interrupt_agent",
    "attach_files_to_response",
    "react_to_user_message",
    "html_render",
    "html_preview",
    "vault_status",
    "vault_list",
    "vault_save_contact",
    "vault_delete_item",
    "browser_fill_login",
    "browser_fill_card",
    "browser_list_connector_logins",
    "browser_fill_connector_login",
    "shared_data_list",
    "shared_data_describe",
    "shared_data_query",
    "shared_data_insert",
    "shared_data_update",
    "shared_data_delete",
    "shared_data_create_table",
    "shared_data_drop_table",
)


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
    # Collaboration and self-description tools are part of the agent contract,
    # not a pack-specific capability.  Keep them available in every pack.
    names.update(name for name in _TEAM_TOOLS if name in registry)
    # A skill can ship the tools its procedure needs.  Without this, read_skill
    # would load instructions that reference tools the agent cannot see.
    try:
        from palimind.agents.skills import skill_tools

        names.update(skill_tools(agent.capabilities.skills))
    except Exception:  # noqa: BLE001 - skills are optional
        pass
    return sorted(
        name for name in names if name in registry and name not in _VIRTUAL_NAMES
    )


def _schema_limit() -> int:
    try:
        return max(0, int(os.environ.get("PALIMIND_AGENT_SCHEMA_LIMIT", "24") or 24))
    except (TypeError, ValueError):
        return 24


def _narrow_tool_names(agent: Agent, query: str, names: list[str]) -> list[str]:
    """Keep the visible schema set small; discovery still reaches the rest."""
    limit = _schema_limit()
    if not limit or len(names) <= limit:
        return names
    from palimind.agents.tool_router import select_tools

    registry = _registry()
    view = {
        name: {
            "description": str(getattr(registry[name], "description", "") or ""),
            "parameters": dict(getattr(registry[name], "parameters", {}) or {}),
        }
        for name in names
    }
    picked = select_tools(query, names, view, top_k=limit, include_core=True)
    # Discovery and skill loading must always be reachable.
    for name in ("tool_search", "tool_describe", "tool_call", "read_skill"):
        if name in names and name not in picked:
            picked.append(name)
    return picked[: max(limit, len(picked))]


def tool_schemas(agent: Agent, query: str = "") -> list[dict[str, Any]]:
    """JSON schemas in the native function-calling format."""
    from palimind.agents.tools.base import parameters_to_schema

    registry = _registry()
    schemas: list[dict[str, Any]] = []
    names = allowed_tool_names(agent, registry)
    if query:
        names = _narrow_tool_names(agent, query, names)
    for name in names:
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
    # Virtual tools are not registry entries: they either suspend the run
    # (ask_user), discover capabilities (tool_search/tool_describe/tool_call),
    # or read a skill body (read_skill).
    for virtual in _VIRTUAL_SCHEMAS:
        if not any(item["function"]["name"] == virtual["function"]["name"] for item in schemas):
            schemas.append(virtual)
    return schemas


_VIRTUAL_SCHEMAS: tuple[dict[str, Any], ...] = (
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
    },
    {
        "type": "function",
        "function": {
            "name": "tool_search",
            "description": (
                "Find tools by describing what you need. Returns matching tool "
                "names and descriptions. Call the chosen tool directly, or use "
                "tool_call when it is not in your visible list."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What you need to do"},
                    "limit": {
                        "type": "integer",
                        "description": "Maximum results (default 8, max 20)",
                        "default": 8,
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_describe",
            "description": (
                "Read the full schema and safety metadata for tools by name. Use "
                "before the first call when the arguments are unclear."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Tool names to describe",
                    }
                },
                "required": ["names"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_call",
            "description": (
                "Invoke a tool that tool_search found but is not in your visible "
                "list. The call goes through the same policy and approval gate."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Exact tool name"},
                    "arguments": {
                        "type": "object",
                        "description": "Arguments for that tool",
                    },
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_skill",
            "description": (
                "Load the full instructions for one installed skill. The prompt "
                "lists only names and descriptions."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_id": {"type": "string", "description": "Skill id from the index"}
                },
                "required": ["skill_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "await_event",
            "description": (
                "End the turn without polling. A routine or manual run wakes the "
                "wait and continues the request in a later task."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "note": {
                        "type": "string",
                        "description": "What you are waiting for and what to do next",
                    },
                    "routine_id": {
                        "type": "string",
                        "description": "Optional routine that should wake this wait",
                    },
                },
                "required": ["note"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_waits",
            "description": "List this agent's open, woken or closed waits.",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {"type": "string", "enum": ["open", "woken", "closed"]}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_wait",
            "description": "Close a wait when the request is done or can no longer be done.",
            "parameters": {
                "type": "object",
                "properties": {"wait_id": {"type": "string"}},
                "required": ["wait_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "routine_list",
            "description": "List this agent's scheduled, watcher, webhook and manual routines.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "routine_create",
            "description": (
                "Create a routine that runs this agent later. Use a cron expression, "
                "an interval such as 'every 15 minutes', or a future ISO timestamp."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "schedule": {"type": "string"},
                    "instructions": {
                        "type": "string",
                        "description": "What the routine should do when it runs",
                    },
                    "kind": {
                        "type": "string",
                        "enum": ["schedule", "watcher", "webhook", "event", "manual"],
                    },
                    "quiet_hours": {"type": "object"},
                    "missed_run_policy": {
                        "type": "string",
                        "enum": ["skip", "run", "catch_up"],
                    },
                },
                "required": ["schedule", "instructions"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "routine_update",
            "description": "Change a routine's schedule, instructions or enabled state.",
            "parameters": {
                "type": "object",
                "properties": {
                    "routine_id": {"type": "string"},
                    "schedule": {"type": "string"},
                    "instructions": {"type": "string"},
                    "enabled": {"type": "boolean"},
                    "quiet_hours": {"type": "object"},
                    "missed_run_policy": {"type": "string"},
                },
                "required": ["routine_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "routine_delete",
            "description": "Delete a routine by id.",
            "parameters": {
                "type": "object",
                "properties": {"routine_id": {"type": "string"}},
                "required": ["routine_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "routine_run",
            "description": "Run a routine once now.",
            "parameters": {
                "type": "object",
                "properties": {"routine_id": {"type": "string"}},
                "required": ["routine_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "spawn_subagent",
            "description": (
                "Delegate one self-contained brief to another local agent and wait "
                "for its result in this turn. Depth, fan-out and capability limits apply."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "agent": {"type": "string", "description": "Agent id or name"},
                    "brief": {"type": "string", "description": "Standalone task brief"},
                },
                "required": ["agent", "brief"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "agent_list",
            "description": "List the agents on this PaliMind host with status and tool packs.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "agent_read",
            "description": "Read one agent's profile, model, capabilities and policy.",
            "parameters": {
                "type": "object",
                "properties": {"agent_id": {"type": "string"}},
                "required": ["agent_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "agent_create",
            "description": (
                "Create a teammate when the user asks for one. The new agent can "
                "only use tool packs the caller already has; it cannot be given "
                "broader autonomy than the caller."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Stable lowercase name"},
                    "display_name": {"type": "string"},
                    "role": {"type": "string", "description": "Short title or remit"},
                    "description": {"type": "string"},
                    "instructions": {"type": "string"},
                    "tool_packs": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Subset of the caller's packs",
                    },
                    "autonomy": {"type": "string", "enum": ["ask", "act"]},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "agent_update",
            "description": (
                "Update profile fields on an agent. It cannot widen access, change "
                "the provider, or unhide an agent."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {"type": "string"},
                    "display_name": {"type": "string"},
                    "role": {"type": "string"},
                    "description": {"type": "string"},
                    "instructions": {"type": "string"},
                    "personality": {"type": "string"},
                    "success_criteria": {"type": "string"},
                },
                "required": ["agent_id"],
            },
        },
    },
)


def search_tools(agent: Agent, query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Deterministically search the enabled tool catalogue."""
    from palimind.agents.tool_router import select_tools

    registry = _registry()
    names = allowed_tool_names(agent, registry)
    if not names:
        return []
    view = {
        name: {
            "description": str(getattr(registry[name], "description", "") or ""),
            "parameters": dict(getattr(registry[name], "parameters", {}) or {}),
        }
        for name in names
    }
    try:
        cap = max(1, min(int(limit or 8), 20))
    except (TypeError, ValueError):
        cap = 8
    picked = select_tools(query, names, view, top_k=cap, include_core=False)
    return [
        {
            "name": name,
            "description": view[name]["description"],
            "tier": int(getattr(registry[name], "tier", 1) or 1),
        }
        for name in picked
    ]


def describe_tools(agent: Agent, names: list[str], limit: int = 10) -> dict[str, Any]:
    """Return schemas and safety metadata for named, enabled tools."""
    from palimind.agents.tools.base import parameters_to_schema

    registry = _registry()
    enabled = set(allowed_tool_names(agent, registry))
    found: list[dict[str, Any]] = []
    missing: list[str] = []
    try:
        cap = max(1, min(int(limit or 10), 20))
    except (TypeError, ValueError):
        cap = 10
    for name in names[:cap]:
        tool = registry.get(name)
        if tool is None or name not in enabled:
            missing.append(name)
            continue
        found.append(
            {
                "name": name,
                "description": str(getattr(tool, "description", "") or ""),
                "parameters": parameters_to_schema(
                    dict(getattr(tool, "parameters", {}) or {})
                ),
                "tier": int(getattr(tool, "tier", 1) or 1),
                "requires_approval": bool(getattr(tool, "requires_approval", False)),
            }
        )
    payload: dict[str, Any] = {"tools": found}
    if missing:
        payload["missing"] = missing
        payload["hint"] = "Use tool_search to find the right name."
    try:
        from palimind.agents.tool_guidance import with_guidance

        with_guidance(payload)
    except Exception:  # noqa: BLE001 - guidance is best-effort
        pass
    return payload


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
