"""The Agent OS turn loop.

One run owns one provider session and one task/thread.  The engine applies
capability filtering, executes tools through the typed registry, persists every
meaningful step and publishes normalized events.  It never writes provider
credentials or raw secrets into a trace.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import (
    BudgetExceededError,
    ProviderUnavailableError,
    RunCancelled,
)
from palimind.agent_os.domain.models import (
    Agent,
    AgentStatus,
    Message,
    PolicyDecision,
    Run,
    RunStatus,
    Thread,
    message_for_model,
)
from palimind.agent_os.engine import resources as resource_probe
from palimind.agent_os.engine.provider import (
    ProviderClient,
    ProviderError,
    get_provider,
)
from palimind.agent_os.engine.tools import (
    ToolExecution,
    ToolExecutor,
    describe_tools,
    search_tools,
    tool_schemas,
    workspace_root,
)
from palimind.agent_os.services import policy as policy_service
from palimind.agent_os.services import reviews as review_service
from palimind.agent_os.services import usage as usage_service
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import threads as thread_store
from palimind.agent_os.store.agents import set_status as set_agent_status

Emit = Callable[[str, dict[str, Any]], Awaitable[None] | None]

_SECRET_KEY = re.compile(r"(secret|token|password|passwd|api[_-]?key|authorization|cookie)", re.I)
_MAX_TOOL_PREVIEW = 4000


@dataclass
class RunControl:
    """A handle the API uses to stop a run."""

    run_id: str
    thread_id: str
    agent_id: str
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    provider: ProviderClient | None = None
    session_id: str = ""
    task: asyncio.Task | None = None

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def cancel(self) -> None:
        self.cancel_event.set()
        if self.provider is not None and self.session_id:
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    loop.create_task(self.provider.interrupt(self.session_id))
            except RuntimeError:
                pass
        if self.task is not None and not self.task.done():
            self.task.cancel()


def _redact(value: Any, *, depth: int = 0) -> Any:
    if depth > 4:
        return "…"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if _SECRET_KEY.search(str(key)):
                out[str(key)] = "***"
            else:
                out[str(key)] = _redact(item, depth=depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [_redact(item, depth=depth + 1) for item in value[:40]]
    if isinstance(value, str):
        return value if len(value) <= 500 else value[:500] + "…"
    return value


def _preview(text: str, limit: int = _MAX_TOOL_PREVIEW) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[:limit] + "…"


def system_prompt(
    agent: Agent,
    *,
    user_text: str = "",
    workspace: Path | None = None,
) -> str:
    """Build the stable prompt: conduct, profile, essential memory, skills.

    Searchable memory is recalled from the current request; skill bodies are
    loaded with ``read_skill`` so the prompt only carries a short index.
    """
    from palimind.agents.conduct import conduct_block

    charter = agent.charter
    lines = [
        conduct_block(
            "Runtime rules\n"
            "- Use tools instead of guessing. Search for a tool before saying you "
            "cannot do the task.\n"
            "- Keep a short checklist for three or more steps; only tool results "
            "count as progress.\n"
            "- If a skill in [SKILLS] matches, call read_skill before improvising.\n"
            "- If a tool is blocked by policy, explain what permission you need "
            "instead of retrying."
        ),
        "",
        f"You are {agent.label}, {agent.role or 'a local teammate'} in PaliMind.",
    ]
    if agent.description:
        lines.append(f"Purpose: {agent.description}")
    if charter.instructions:
        lines.extend(["", "Instructions:", charter.instructions.strip()])
    if charter.personality:
        lines.append(f"Manner: {charter.personality.strip()}")
    if charter.success_criteria:
        lines.append(f"Success criteria: {charter.success_criteria.strip()}")

    if str(getattr(agent, "memory_scope", "agent") or "agent") != "off":
        try:
            from palimind.agents.memory import essential_memories, recall_memory

            essential = essential_memories(agent.id)
            if essential:
                lines.extend(["", "[ESSENTIAL MEMORY]"])
                lines.extend(
                    f"- [{entry.get('type', 'fact')}] {str(entry.get('content', ''))[:400]}"
                    for entry in essential
                )
            essential_ids = {entry.get("id") for entry in essential}
            recalled = recall_memory(agent.id, user_text, k=8) if user_text else []
            recalled = [
                entry
                for entry in recalled
                if not entry.get("essential") or entry.get("id") not in essential_ids
            ]
            if recalled:
                lines.extend(["", "[AGENT MEMORY]"])
                lines.extend(
                    f"- [{entry.get('type', 'fact')}] {str(entry.get('content', ''))[:400]}"
                    for entry in recalled
                )
        except Exception:  # noqa: BLE001 - memory must never block a run
            pass

    try:
        from palimind.agents.skills import skill_index

        index = skill_index(agent.capabilities.skills, workspace_root=workspace)
        if index:
            lines.extend(["", index.strip()])
    except Exception:  # noqa: BLE001 - skills must never block a run
        pass

    root = workspace or workspace_root(agent)
    lines.extend(
        [
            "",
            f"Your workspace is {root}. Write long deliverables there and summarize "
            "them in chat.",
        ]
    )
    return "\n".join(lines)


def compact_messages(
    messages: list[dict[str, Any]],
    *,
    max_chars: int = 48_000,
    keep_last: int = 12,
) -> list[dict[str, Any]]:
    """Bound the turn context while keeping the newest exchange intact.

    Older messages become a short extracted note instead of disappearing, so
    the model still knows what happened without replaying the full transcript.
    """
    if not messages:
        return messages
    size = sum(len(str(item.get("content") or "")) for item in messages)
    if size <= max_chars or len(messages) <= keep_last + 2:
        return messages
    system = [item for item in messages if item.get("role") == "system"]
    rest = [item for item in messages if item.get("role") != "system"]
    head = rest[: max(0, len(rest) - keep_last)]
    tail = rest[-keep_last:]
    notes: list[str] = []
    used = 0
    for item in head:
        text = " ".join(str(item.get("content") or "").split())
        if not text:
            continue
        line = f"- {item.get('role', 'message')}: {text[:300]}"
        if used + len(line) > max(1000, max_chars // 4):
            break
        notes.append(line)
        used += len(line)
    condensed = {
        "role": "user",
        "content": (
            "[Earlier conversation condensed to fit the context window]\n"
            + "\n".join(notes)
            + "\n[End of condensed history; continue from the newest messages.]"
        ),
    }
    return system + [condensed] + tail


class AgentEngine:
    """Runs one turn (and its tool steps) for one agent and thread."""

    def __init__(
        self,
        *,
        provider_factory: Callable[[str], ProviderClient | None] | None = None,
        tool_executor: ToolExecutor | None = None,
        emit: Emit | None = None,
        max_iterations: int = 12,
        resource_sampler: Callable[[], Any] | None = None,
    ) -> None:
        self._provider_factory = provider_factory or get_provider
        self._tools = tool_executor or ToolExecutor()
        self._emit = emit
        self.max_iterations = max(1, int(max_iterations))
        self._resource_sampler = resource_sampler or resource_probe.new_sampler
        try:
            self.approval_timeout = max(
                1.0, float(os.environ.get("PALIMIND_REVIEW_TIMEOUT", "600") or 600)
            )
        except (TypeError, ValueError):
            self.approval_timeout = 600.0

    async def _publish(self, event_type: str, data: dict[str, Any]) -> None:
        if self._emit is not None:
            result = self._emit(event_type, data)
            if asyncio.iscoroutine(result):
                await result
            return
        await ev.publish(event_type, data, persist=not event_type.endswith("delta"))

    def _trace(self, run: Run, event_type: str, data: dict[str, Any]) -> None:
        item = {
            "type": event_type,
            "ts": data.get("ts") or time.time(),
            **data,
        }
        run.trace.append(item)
        try:
            run_store.append_trace(run.id, item)
        except Exception:  # noqa: BLE001 - trace is best-effort, never fatal
            pass

    async def run(
        self,
        agent: Agent,
        thread: Thread,
        run: Run,
        *,
        user_text: str = "",
        history: list[Message] | None = None,
        control: RunControl | None = None,
        subagent_depth: int = 0,
    ) -> Run:
        control = control or RunControl(run_id=run.id, thread_id=thread.id, agent_id=agent.id)
        run.status = RunStatus.RUNNING
        run.started_at = run.started_at or _now(run)
        run.updated_at = run.started_at
        sampler = self._resource_sampler()
        try:
            sampler.start()
        except Exception:  # noqa: BLE001 - resource sampling is best-effort
            sampler = None
        account_token = None
        account: dict[str, Any] | None = None
        try:
            from palimind.agents.providers.accounts import activate, get_account

            account_id = str(agent.model.account_id or "")
            account = get_account(account_id) if account_id else None
            account_token = activate(account)
        except Exception:  # noqa: BLE001 - an account must not break the turn
            account_token = None
            account = None
        provider = self._provider_factory(str(agent.model.provider or "ollama"))
        if provider is None:
            # Backup models are an ordered list of {provider, model}.  Use the
            # first one that is actually installed instead of failing the run.
            for fallback in agent.model.fallback:
                if not isinstance(fallback, dict):
                    continue
                pid = str(fallback.get("provider") or agent.model.provider or "ollama")
                candidate = self._provider_factory(pid)
                if candidate is None:
                    continue
                provider = candidate
                agent.model.provider = pid
                if fallback.get("model"):
                    agent.model.model = str(fallback["model"])
                break
        if provider is not None and agent.model.fallback:
            # A provider can be registered but its CLI/server not running.
            # Probe before the turn starts so a configured backup can take
            # over without failing a message.
            try:
                await asyncio.wait_for(provider.list_models(), 3.0)
            except Exception:  # noqa: BLE001 - probe failure means try a backup
                for fallback in agent.model.fallback:
                    if not isinstance(fallback, dict):
                        continue
                    pid = str(fallback.get("provider") or "")
                    candidate = self._provider_factory(pid) if pid else None
                    if candidate is None:
                        continue
                    try:
                        await asyncio.wait_for(candidate.list_models(), 3.0)
                    except Exception:  # noqa: BLE001 - try the next backup
                        continue
                    provider = candidate
                    agent.model.provider = pid
                    if fallback.get("model"):
                        agent.model.model = str(fallback["model"])
                    await self._publish(
                        ev.SYSTEM_WARNING,
                        {
                            "agent_id": agent.id,
                            "code": "model_fallback",
                            "message": f"Primary provider is unavailable; using {pid}.",
                        },
                    )
                    break
        if provider is not None and account:
            try:
                from palimind.agents.providers.accounts import configure_client

                configure_client(provider, account)
            except Exception:  # noqa: BLE001 - account isolation is best effort
                pass
        if provider is None:
            raise ProviderUnavailableError(
                f"Provider '{agent.model.provider}' is not available. Install it or choose "
                "another provider in Settings."
            )
        run.provider = provider.id
        run.model = agent.model.model
        control.provider = provider
        run_store.update_run(run)
        await self._publish(
            ev.RUN_STARTED,
            {
                "run_id": run.id,
                "thread_id": thread.id,
                "agent_id": agent.id,
                "provider": run.provider,
                "model": run.model,
            },
        )
        await self._publish(ev.AGENT_STATUS, {"agent_id": agent.id, "status": "working"})
        agent.status = AgentStatus.WORKING
        try:
            set_agent_status(agent.id, AgentStatus.WORKING)
        except Exception:  # noqa: BLE001 - status persistence is best-effort
            pass

        partial = ""
        visuals: list[dict[str, Any]] = []
        session_id = ""
        run_allow: set[str] = set()
        started_monotonic = time.monotonic()
        budget_warned = False
        try:
            budget = usage_service.run_start_check(agent)
            if budget.get("decision") == "block":
                raise BudgetExceededError(
                    f"Budget exhausted for this agent: {budget.get('reason') or 'limit reached'}"
                )
            if budget.get("decision") == "ask":
                await self._publish(
                    ev.SYSTEM_WARNING,
                    {
                        "agent_id": agent.id,
                        "code": "budget_threshold",
                        "message": f"Budget at {int(budget.get('ratio', 0) * 100)}%: "
                        f"{budget.get('reason')}",
                    },
                )
                budget_warned = True
            policy_rules = policy_service.rules_for_agent(agent)
            workspace = workspace_root(agent)
            schemas = tool_schemas(agent, query=user_text)
            if schemas and not getattr(provider.capabilities, "tools", False):
                raise ProviderUnavailableError(
                    f"Provider '{provider.id}' cannot call tools; disable tools or choose "
                    "another provider."
                )
            instructions = system_prompt(agent, user_text=user_text, workspace=workspace)
            if not str(agent.model.model or "").strip():
                raise ProviderUnavailableError(
                    "Choose a model for this agent before starting a run."
                )
            if thread.provider_session_id:
                session_id = await provider.resume_session(
                    thread.id,
                    thread.provider_session_id,
                    model=agent.model.model,
                    system_prompt=instructions,
                    tools=schemas,
                )
            else:
                session_id = await provider.start_session(
                    thread.id,
                    model=agent.model.model,
                    system_prompt=instructions,
                    tools=schemas,
                )
            control.session_id = session_id or thread.id
            if control.session_id and control.session_id != thread.provider_session_id:
                thread.provider_session_id = control.session_id
                thread_store.set_provider_session(thread.id, control.session_id)

            messages: list[dict[str, Any]] = [{"role": "system", "content": instructions}]
            history = history if history is not None else thread_store.list_messages(thread.id)
            messages.extend(message_for_model(item) for item in history)
            if user_text and not any(
                item.role == "user" and item.content == user_text for item in history[-2:]
            ):
                messages.append({"role": "user", "content": user_text})
            messages = compact_messages(messages)

            answer = ""
            for iteration in range(1, self.max_iterations + 1):
                self._check_cancel(control)
                await self._publish(
                    ev.RUN_STEP,
                    {
                        "run_id": run.id,
                        "thread_id": thread.id,
                        "label": "Thinking" if iteration == 1 else "Working",
                        "phase": "think",
                        "iteration": iteration,
                    },
                )
                text, calls, usage = await self._consume_turn(
                    control, provider, session_id, messages, agent, run, schemas
                )
                if text:
                    answer = text
                if usage:
                    _merge_usage(run, usage)
                    if sampler is not None:
                        try:
                            sampler.sample()
                        except Exception:  # noqa: BLE001
                            pass
                    run_store.update_run(run)
                    await self._publish(
                        ev.RUN_USAGE,
                        {"run_id": run.id, "thread_id": thread.id, **run.usage},
                    )
                progress = usage_service.run_progress_check(
                    agent, run, time.monotonic() - started_monotonic
                )
                if progress.get("decision") == "block":
                    await self._publish(
                        ev.SYSTEM_WARNING,
                        {
                            "agent_id": agent.id,
                            "code": "budget_exceeded",
                            "message": progress.get("reason") or "Budget limit reached",
                        },
                    )
                    raise BudgetExceededError(
                        f"Budget exhausted during the run: {progress.get('reason')}"
                    )
                if progress.get("decision") == "ask" and not budget_warned:
                    budget_warned = True
                    await self._publish(
                        ev.SYSTEM_WARNING,
                        {
                            "agent_id": agent.id,
                            "code": "budget_threshold",
                            "message": f"Budget at {int(progress.get('ratio', 0) * 100)}%: "
                            f"{progress.get('reason')}",
                        },
                    )
                partial = answer

                if not calls:
                    break

                self._check_cancel(control)
                messages.append(
                    {
                        "role": "assistant",
                        "content": text or f"[tool call: {calls[0].get('name') or 'tool'}]",
                    }
                )
                for call in calls:
                    self._check_cancel(control)
                    name = str(call.get("name") or "")
                    arguments = dict(call.get("arguments") or {})
                    await self._publish(
                        ev.RUN_TOOL,
                        {
                            "run_id": run.id,
                            "thread_id": thread.id,
                            "tool": name,
                            "status": "running",
                            "args": _redact(arguments),
                        },
                    )
                    if name == "spawn_subagent":
                        try:
                            from palimind.agent_os.services import subagents as subagent_service

                            payload = await subagent_service.run_subagent(
                                self,
                                agent,
                                run.id,
                                str(arguments.get("agent") or arguments.get("agent_id") or ""),
                                str(arguments.get("brief") or arguments.get("task") or ""),
                                depth=subagent_depth,
                            )
                            result = ToolExecution(
                                name=name,
                                ok=payload["status"] == "completed",
                                output=json.dumps(payload),
                                error=payload.get("error") or None,
                            )
                        except Exception as exc:  # noqa: BLE001 - model-readable error
                            result = ToolExecution(name=name, ok=False, error=str(exc))
                    if name in ("await_event", "list_waits", "close_wait"):
                        from palimind.agent_os.services import waits as wait_service

                        try:
                            if name == "await_event":
                                payload = wait_service.open_wait(
                                    agent.id,
                                    str(arguments.get("note") or ""),
                                    routine_id=str(arguments.get("routine_id") or ""),
                                )
                            elif name == "list_waits":
                                payload = {
                                    "waits": wait_service.list_waits(
                                        agent.id, status=str(arguments.get("status") or "")
                                    )
                                }
                            else:
                                payload = wait_service.close_wait(
                                    agent.id, str(arguments.get("wait_id") or "")
                                )
                            result = ToolExecution(
                                name=name, ok=True, output=json.dumps(payload)
                            )
                        except Exception as exc:  # noqa: BLE001 - model-readable error
                            result = ToolExecution(name=name, ok=False, error=str(exc))
                    if name in (
                        "routine_list",
                        "routine_create",
                        "routine_update",
                        "routine_delete",
                        "routine_run",
                    ):
                        from palimind.agent_os.services import triggers as trigger_service
                        from palimind.agent_os.store import triggers as trigger_store

                        try:
                            if name == "routine_list":
                                payload = trigger_service.list_triggers(agent.id)
                                result = ToolExecution(
                                    name=name, ok=True, output=json.dumps(payload)
                                )
                            elif name == "routine_create":
                                payload = trigger_service.create_trigger(
                                    agent.id,
                                    {
                                        "schedule": str(arguments.get("schedule") or ""),
                                        "template": str(arguments.get("instructions") or ""),
                                        "kind": str(arguments.get("kind") or "schedule"),
                                        "quiet_hours": dict(arguments.get("quiet_hours") or {}),
                                        "missed_run_policy": str(
                                            arguments.get("missed_run_policy") or "skip"
                                        ),
                                    },
                                )
                                result = ToolExecution(
                                    name=name, ok=True, output=json.dumps(payload)
                                )
                            else:
                                trigger_id = str(
                                    arguments.get("routine_id") or arguments.get("trigger_id") or ""
                                )
                                trigger = trigger_store.require_trigger(trigger_id)
                                if str(trigger.target_id) != str(agent.id):
                                    raise ValueError("That routine belongs to another agent")
                                if name == "routine_update":
                                    payload = trigger_service.update_trigger(
                                        trigger_id,
                                        {
                                            key: value
                                            for key, value in {
                                                "schedule": arguments.get("schedule"),
                                                "template": arguments.get("instructions"),
                                                "enabled": arguments.get("enabled"),
                                                "quiet_hours": arguments.get("quiet_hours"),
                                                "missed_run_policy": arguments.get(
                                                    "missed_run_policy"
                                                ),
                                            }.items()
                                            if value is not None
                                        },
                                    )
                                elif name == "routine_delete":
                                    payload = trigger_service.delete_trigger(trigger_id)
                                else:
                                    payload = trigger_service.run_now(trigger_id)
                                result = ToolExecution(
                                    name=name, ok=True, output=json.dumps(payload)
                                )
                        except Exception as exc:  # noqa: BLE001 - model-readable error
                            result = ToolExecution(name=name, ok=False, error=str(exc))
                    if name in ("agent_list", "agent_read", "agent_create", "agent_update"):
                        from palimind.agent_os.services import agents as agent_service

                        try:
                            if name == "agent_list":
                                payload = agent_service.tool_list_agents()
                                result = ToolExecution(
                                    name=name, ok=True, output=json.dumps(payload)
                                )
                            elif name == "agent_read":
                                payload = agent_service.tool_read_agent(
                                    str(arguments.get("agent_id") or "")
                                )
                                result = ToolExecution(
                                    name=name, ok=True, output=json.dumps(payload)
                                )
                            elif name == "agent_create":
                                payload = agent_service.tool_create_agent(agent, arguments)
                                result = ToolExecution(
                                    name=name, ok=True, output=json.dumps(payload)
                                )
                            else:
                                payload = agent_service.tool_update_agent(agent, arguments)
                                result = ToolExecution(
                                    name=name, ok=True, output=json.dumps(payload)
                                )
                        except Exception as exc:  # noqa: BLE001 - model-readable error
                            result = ToolExecution(name=name, ok=False, error=str(exc))
                    if name == "tool_call":
                        inner = dict(arguments or {})
                        target = str(inner.get("name") or "").strip()
                        arguments = dict(inner.get("arguments") or {})
                        name = target
                        if not target:
                            result = ToolExecution(
                                name="tool_call",
                                ok=False,
                                error="tool_call needs a tool name.",
                            )
                    if name == "tool_search":
                        query = str(arguments.get("query") or "")
                        try:
                            limit = int(arguments.get("limit") or 8)
                        except (TypeError, ValueError):
                            limit = 8
                        result = ToolExecution(
                            name=name,
                            ok=True,
                            output=json.dumps(search_tools(agent, query, limit)),
                        )
                    elif name == "tool_describe":
                        raw = arguments.get("names")
                        names = (
                            [str(item) for item in raw]
                            if isinstance(raw, (list, tuple))
                            else [part.strip() for part in str(raw or "").split(",") if part.strip()]
                        )
                        result = ToolExecution(
                            name=name,
                            ok=bool(names),
                            output=json.dumps(describe_tools(agent, names)),
                            error=None if names else "tool_describe needs at least one name.",
                        )
                    elif name == "read_skill":
                        from palimind.agents.skills import read_skill as _read_skill

                        skill_id = str(arguments.get("skill_id") or "").strip()
                        selected = {str(item) for item in agent.capabilities.skills}
                        if skill_id and skill_id not in selected:
                            result = ToolExecution(
                                name=name,
                                ok=False,
                                error=f"Skill '{skill_id}' is not attached to this agent.",
                            )
                        else:
                            output = _read_skill(skill_id, workspace_root=workspace)
                            result = ToolExecution(
                                name=name,
                                ok=not output.startswith("Error:"),
                                output=output,
                                error=output if output.startswith("Error:") else None,
                            )
                    elif name == "ask_user":
                        question = str(
                            arguments.get("question") or arguments.get("text") or ""
                        ).strip()
                        options = [
                            str(item) for item in (arguments.get("options") or []) if str(item)
                        ]
                        review = review_service.create_question(
                            agent, run, thread, question=question, options=options
                        )
                        await self._enter_waiting(agent, run, thread, "Waiting for you")
                        resolved = await review_service.wait_for_decision(
                            review.id, control, timeout=self.approval_timeout
                        )
                        agent = agent_store.get_agent(agent.id) or agent
                        await self._resume_running(agent, run, thread)
                        if resolved.status.value == "approved" and resolved.decision:
                            result = ToolExecution(
                                name=name, ok=True, output=resolved.decision
                            )
                        else:
                            result = ToolExecution(
                                name=name, ok=False, error="The user did not answer."
                            )
                    elif name == "spawn_subagent":
                        # The subagent tool already produced its result above.
                        pass
                    elif name in ("await_event", "list_waits", "close_wait"):
                        # The wait tool already produced its result above.
                        pass
                    elif name in (
                        "routine_list",
                        "routine_create",
                        "routine_update",
                        "routine_delete",
                        "routine_run",
                    ):
                        # The routine tool already produced its result above.
                        pass
                    elif name in ("agent_list", "agent_read", "agent_create", "agent_update"):
                        # The profile tool already produced its result above.
                        pass
                    elif not name:
                        # tool_call without a target: the error is already set.
                        pass
                    else:
                        tool, decision, prepare_error = self._tools.prepare(
                            agent,
                            name,
                            arguments,
                            rules=policy_rules,
                            allow_actions=run_allow,
                            workspace=workspace,
                        )
                        if prepare_error:
                            result = ToolExecution(name=name, ok=False, error=prepare_error)
                        elif decision is None:
                            result = ToolExecution(
                                name=name, ok=False, error="Tool is unavailable."
                            )
                        elif decision.decision == PolicyDecision.BLOCK:
                            policy_service.audit_decision(
                                agent,
                                run_id=run.id,
                                task_id=run.task_id,
                                tool=name,
                                arguments=arguments,
                                decision=decision,
                                user_decision="blocked",
                            )
                            result = ToolExecution(
                                name=name,
                                ok=False,
                                error=f"Blocked by policy: {decision.reason}.",
                                decision=decision,
                            )
                        elif decision.decision == PolicyDecision.ASK:
                            review = review_service.create_approval(
                                agent,
                                run,
                                thread,
                                tool=name,
                                arguments=arguments,
                                decision=decision,
                            )
                            await self._enter_waiting(
                                agent, run, thread, "Waiting for your approval"
                            )
                            resolved = await review_service.wait_for_decision(
                                review.id, control, timeout=self.approval_timeout
                            )
                            agent = agent_store.get_agent(agent.id) or agent
                            policy_rules = policy_service.rules_for_agent(agent)
                            await self._resume_running(agent, run, thread)
                            if resolved.status.value == "approved":
                                effective_args = arguments
                                edited_args = resolved.evidence.get("edited_args")
                                if isinstance(edited_args, dict):
                                    effective_args = dict(edited_args)
                                if str(resolved.decision or "").endswith(":task"):
                                    run_allow.add(decision.action_class.value)
                                if isinstance(edited_args, dict):
                                    tool2, decision2, error2 = self._tools.prepare(
                                        agent,
                                        name,
                                        effective_args,
                                        rules=policy_rules,
                                        allow_actions=run_allow,
                                        workspace=workspace,
                                    )
                                    if error2 or decision2 is None or decision2.hard_block:
                                        result = ToolExecution(
                                            name=name,
                                            ok=False,
                                            error=(
                                                "The edited action is blocked: "
                                                f"{decision2.reason if decision2 else error2}"
                                            ),
                                            decision=decision2,
                                        )
                                    else:
                                        result = await self._tools.execute_prepared(
                                            agent,
                                            tool2 or tool,
                                            name,
                                            effective_args,
                                            decision=decision2,
                                            run_id=run.id,
                                            thread_id=thread.id,
                                        )
                                else:
                                    result = await self._tools.execute_prepared(
                                        agent,
                                        tool,
                                        name,
                                        effective_args,
                                        decision=decision,
                                        run_id=run.id,
                                        thread_id=thread.id,
                                    )
                                policy_service.audit_decision(
                                    agent,
                                    run_id=run.id,
                                    task_id=run.task_id,
                                    tool=name,
                                    arguments=effective_args,
                                    decision=decision,
                                    user_decision="allow",
                                )
                            else:
                                policy_service.audit_decision(
                                    agent,
                                    run_id=run.id,
                                    task_id=run.task_id,
                                    tool=name,
                                    arguments=arguments,
                                    decision=decision,
                                    user_decision="block",
                                )
                                result = ToolExecution(
                                    name=name,
                                    ok=False,
                                    error=(
                                        "The user blocked this action. Do not retry it; "
                                        "explain what you need instead."
                                    ),
                                    decision=decision,
                                )
                        else:
                            assert tool is not None
                            policy_service.audit_decision(
                                agent,
                                run_id=run.id,
                                task_id=run.task_id,
                                tool=name,
                                arguments=arguments,
                                decision=decision,
                                user_decision="",
                            )
                            result = await self._tools.execute_prepared(
                                agent,
                                tool,
                                name,
                                arguments,
                                decision=decision,
                                run_id=run.id,
                                thread_id=thread.id,
                            )
                    await self._publish(
                        ev.RUN_TOOL,
                        {
                            "run_id": run.id,
                            "thread_id": thread.id,
                            "tool": name,
                            "status": "ok" if result.ok else "error",
                            "duration_ms": result.duration_ms,
                            "decision": result.decision.to_dict() if result.decision else None,
                            "output": _preview(result.output),
                            "error": _preview(result.error),
                        },
                    )
                    try:
                        from palimind.agent_os.services import desk as desk_service

                        desk_service.record_tool_action(
                            agent, run.id, name, arguments, result
                        )
                    except Exception:  # noqa: BLE001 - desk logging is best-effort
                        pass
                    self._trace(
                        run,
                        ev.RUN_TOOL,
                        {
                            "tool": name,
                            "status": "ok" if result.ok else "error",
                            "args": _redact(arguments),
                            "output": _preview(result.output, 1000),
                            "error": _preview(result.error, 1000),
                        },
                    )
                    if result.ok and name == "html_render":
                        try:
                            parsed = json.loads(result.output)
                            visual = parsed.get("visual") if isinstance(parsed, dict) else None
                            if isinstance(visual, dict) and visual.get("url"):
                                visuals.append(
                                    {
                                        "kind": "visual",
                                        "id": visual.get("id"),
                                        "url": visual.get("url"),
                                        "title": visual.get("title") or "Visual reply",
                                        "height": int(visual.get("height") or 600),
                                        "created_at": visual.get("created_at"),
                                    }
                                )
                        except (TypeError, ValueError, json.JSONDecodeError):
                            pass
                    body = result.output if result.ok else (result.error or result.output)
                    messages.append(
                        {
                            "role": "user",
                            "content": f"Tool '{name}' returned:\n{_preview(body, 8000)}",
                        }
                    )
                continue

            self._check_cancel(control)
            message = self._save_assistant(agent, thread, run, answer, attachments=visuals)
            run.status = RunStatus.COMPLETED
            run.output = answer
            run.finished_at = _now(run)
            _finish_resources(run, sampler)
            run_store.update_run(run)
            if message is not None:
                await self._publish(ev.MESSAGE_CREATED, message.to_dict())
            await self._publish(
                ev.RUN_COMPLETED,
                {
                    "run_id": run.id,
                    "thread_id": thread.id,
                    "agent_id": agent.id,
                    "status": "completed",
                    "output": _preview(answer),
                    "message": message.to_dict() if message is not None else None,
                },
            )
        except (RunCancelled, asyncio.CancelledError):
            message = self._save_assistant(agent, thread, run, partial, attachments=visuals)
            run.status = RunStatus.CANCELLED
            run.output = partial
            run.finished_at = _now(run)
            _finish_resources(run, sampler)
            run_store.update_run(run)
            if message is not None:
                await self._publish(ev.MESSAGE_CREATED, message.to_dict())
            await self._publish(
                ev.RUN_COMPLETED,
                {
                    "run_id": run.id,
                    "thread_id": thread.id,
                    "agent_id": agent.id,
                    "status": "cancelled",
                    "output": _preview(partial),
                    "message": message.to_dict() if message is not None else None,
                },
            )
        except Exception as exc:  # noqa: BLE001 - every failure becomes a run event
            run.status = RunStatus.FAILED
            run.error = str(exc)
            run.finished_at = _now(run)
            _finish_resources(run, sampler)
            run_store.update_run(run)
            await self._publish(
                ev.RUN_FAILED,
                {
                    "run_id": run.id,
                    "thread_id": thread.id,
                    "agent_id": agent.id,
                    "error": str(exc),
                },
            )
        finally:
            if account_token is not None:
                try:
                    from palimind.agents.providers.accounts import reset

                    reset(account_token)
                except Exception:  # noqa: BLE001
                    pass
            agent.status = AgentStatus.IDLE
            try:
                set_agent_status(agent.id, AgentStatus.IDLE)
            except Exception:  # noqa: BLE001
                pass
            try:
                # Owned adapters are cheap stateless clients. Legacy adapters
                # (Codex/Claude/ACP) are shared registry instances; closing one
                # here would tear down another run's process.
                if provider.id in ("fake", "ollama", "opencode"):
                    await provider.close()
            except Exception:  # noqa: BLE001
                pass
            await self._publish(ev.AGENT_STATUS, {"agent_id": agent.id, "status": "idle"})
        return run_store.get_run(run.id) or run

    async def _enter_waiting(
        self, agent: Agent, run: Run, thread: Thread, label: str
    ) -> None:
        run.status = RunStatus.WAITING
        run_store.update_run(run)
        agent.status = AgentStatus.WAITING
        try:
            set_agent_status(agent.id, AgentStatus.WAITING)
        except Exception:  # noqa: BLE001
            pass
        await self._publish(
            ev.RUN_STEP,
            {
                "run_id": run.id,
                "thread_id": thread.id,
                "label": label,
                "phase": "waiting",
            },
        )
        await self._publish(ev.AGENT_STATUS, {"agent_id": agent.id, "status": "waiting"})

    async def _resume_running(self, agent: Agent, run: Run, thread: Thread) -> None:
        run.status = RunStatus.RUNNING
        run_store.update_run(run)
        agent.status = AgentStatus.WORKING
        try:
            set_agent_status(agent.id, AgentStatus.WORKING)
        except Exception:  # noqa: BLE001
            pass
        await self._publish(
            ev.RUN_STEP,
            {
                "run_id": run.id,
                "thread_id": thread.id,
                "label": "Continuing",
                "phase": "think",
            },
        )
        await self._publish(ev.AGENT_STATUS, {"agent_id": agent.id, "status": "working"})

    def _check_cancel(self, control: RunControl) -> None:
        if control.cancelled:
            raise RunCancelled("Run cancelled")

    async def _consume_turn(
        self,
        control: RunControl,
        provider: ProviderClient,
        session_id: str,
        messages: list[dict[str, Any]],
        agent: Agent,
        run: Run,
        schemas: list[dict[str, Any]] | None = None,
    ) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
        text = ""
        calls: list[dict[str, Any]] = []
        usage: dict[str, Any] = {}
        try:
            async for event in provider.send_turn(
                session_id,
                messages,
                model=agent.model.model,
                effort=agent.model.effort,
                tools=schemas if schemas is not None else tool_schemas(agent),
            ):
                self._check_cancel(control)
                kind = event.type
                payload = dict(event.payload or {})
                if kind == "message_delta":
                    chunk = str(payload.get("text") or "")
                    if chunk:
                        text += chunk
                        await self._publish(
                            ev.MESSAGE_DELTA,
                            {
                                "run_id": run.id,
                                "thread_id": run.thread_id,
                                "text": chunk,
                                "full": text,
                            },
                        )
                elif kind == "message":
                    value = str(payload.get("text") or payload.get("content") or "")
                    if value:
                        text = value
                        await self._publish(
                            ev.MESSAGE_DELTA,
                            {
                                "run_id": run.id,
                                "thread_id": run.thread_id,
                                "text": value,
                                "full": text,
                            },
                        )
                elif kind == "thought":
                    thought = str(payload.get("text") or "")
                    if thought:
                        self._trace(run, ev.RUN_STEP, {"label": thought[:500], "phase": "thought"})
                        await self._publish(
                            ev.RUN_STEP,
                            {
                                "run_id": run.id,
                                "thread_id": run.thread_id,
                                "label": thought[:500],
                                "phase": "thought",
                            },
                        )
                elif kind == "tool_call":
                    calls.append(
                        {
                            "name": str(payload.get("name") or payload.get("tool") or ""),
                            "arguments": dict(payload.get("arguments") or {}),
                        }
                    )
                elif kind == "usage":
                    usage.update(
                        {key: value for key, value in payload.items() if key != "type"}
                    )
                elif kind == "error":
                    raise ProviderError(str(payload.get("message") or "provider error"))
                elif kind == "turn_completed":
                    value = str(payload.get("text") or "")
                    if value and not text:
                        text = value
        except ProviderError:
            raise
        return text, [call for call in calls if call.get("name")], usage

    def _save_assistant(
        self,
        agent: Agent,
        thread: Thread,
        run: Run,
        text: str,
        *,
        attachments: list[dict[str, Any]] | None = None,
    ) -> Message | None:
        visual = list(attachments or [])
        if not str(text or "").strip() and not visual:
            return None
        content = str(text or "").strip()
        if not content and visual:
            content = str(visual[0].get("title") or "Visual reply")
        message = Message(
            id=ids.message_id(),
            thread_id=thread.id,
            author_kind="agent",
            author_id=agent.id,
            role="assistant",
            content=content,
            attachments=visual,
        )
        thread_store.append_message(message)
        return message


def _now(run: Run) -> str:
    from palimind.agent_os.domain.models import utc_now

    return utc_now()


def _finish_resources(run: Run, sampler: Any) -> None:
    if sampler is None:
        return
    try:
        usage = sampler.stop()
    except Exception:  # noqa: BLE001 - sampling is best-effort
        return
    if not usage:
        return
    current = dict(run.usage or {})
    current["cpu_ms"] = int(current.get("cpu_ms") or 0) + int(usage.get("cpu_ms") or 0)
    current["peak_memory_kb"] = max(
        int(current.get("peak_memory_kb") or 0),
        int(usage.get("peak_memory_kb") or 0),
    )
    run.usage = current


def _merge_usage(run: Run, usage: dict[str, Any]) -> None:
    current = dict(run.usage or {})

    def _number(value: Any) -> float:
        try:
            return float(value or 0)
        except (TypeError, ValueError):
            return 0.0

    current["prompt_tokens"] = int(
        _number(current.get("prompt_tokens")) + _number(usage.get("prompt_tokens"))
    )
    current["completion_tokens"] = int(
        _number(current.get("completion_tokens")) + _number(usage.get("completion_tokens"))
    )
    current["cost"] = round(
        _number(current.get("cost")) + _number(usage.get("cost")), 6
    )
    for key, value in usage.items():
        if key not in current and key not in ("prompt_tokens", "completion_tokens", "cost"):
            current[key] = value
    run.usage = current


def json_digest(value: Any) -> str:
    import hashlib

    body = json.dumps(value, sort_keys=True, default=str).encode("utf-8")
    return "sha256:" + hashlib.sha256(body).hexdigest()


__all__ = ["AgentEngine", "RunControl", "system_prompt", "json_digest"]
