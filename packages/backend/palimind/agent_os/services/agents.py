"""Agent read models and write use-cases."""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import NotFoundError, ValidationError
from palimind.agent_os.domain.models import (
    Agent,
    AgentCapabilities,
    AgentModel,
    AgentPolicy,
    AgentStatus,
    AgentWorkspace,
    ThreadKind,
)
from palimind.agent_os.engine.provider import get_provider
from palimind.agent_os.engine.tools import tool_inventory
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import memory as memory_store
from palimind.agent_os.store import reviews as review_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import threads as thread_store
from palimind.agent_os.store import work as work_store

_NAME_RE = re.compile(r"^[\w-]{1,64}$")
_SLUG_RE = re.compile(r"[^\w-]+", re.UNICODE)


def slugify(value: str) -> str:
    text = _SLUG_RE.sub("-", str(value or "").strip().lower()).strip("-")
    return text[:64]


def _epoch(iso_value: str | None) -> float | None:
    if not iso_value:
        return None
    try:
        return datetime.fromisoformat(iso_value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _normalise_autonomy(value: Any) -> str:
    text = str(value or "ask").strip().lower()
    if text in ("act", "high", "auto", "autonomous"):
        return "act"
    if text in ("off", "blocked"):
        return "off"
    # semi / supervised / low / default all mean "ask before risky actions".
    return "ask"


def validate_name(name: str) -> str:
    text = str(name or "").strip()
    if not text:
        raise ValidationError("Agent name is required")
    if not _NAME_RE.match(text):
        raise ValidationError(
            "Agent name may contain letters, numbers, underscores and hyphens (max 64)"
        )
    return text


def agent_from_payload(payload: dict[str, Any]) -> Agent:
    data = _as_dict(payload)
    display_name = str(
        data.get("display_name") or data.get("title") or data.get("name") or ""
    ).strip()
    name = str(data.get("name") or "").strip()
    if not name:
        name = slugify(display_name)
    name = validate_name(name)
    if not display_name:
        display_name = name
    role = str(data.get("role") or data.get("title") or "").strip()

    charter = _as_dict(data.get("charter"))
    model = _as_dict(data.get("model"))
    capabilities = _as_dict(data.get("capabilities"))
    policy = _as_dict(data.get("policy"))
    workspace = _as_dict(data.get("workspace"))

    provider = str(model.get("provider") or data.get("provider") or "ollama").strip() or "ollama"
    raw_model = data.get("model")
    model_name = str(
        model.get("model") or ("" if isinstance(raw_model, dict) else raw_model) or ""
    ).strip()
    effort = str(model.get("effort") or data.get("reasoning_effort") or "auto").strip() or "auto"
    raw_fallback = model.get("fallback") or data.get("backup_models") or []
    fallback = (
        [dict(item) for item in raw_fallback if isinstance(item, dict)]
        if isinstance(raw_fallback, list)
        else []
    )
    autonomy = _normalise_autonomy(
        policy.get("autonomy") or data.get("autonomy") or data.get("autonomy_level")
    )

    packs = capabilities.get("tool_packs")
    if packs is None:
        pack = str(data.get("tool_pack") or "").strip()
        packs = [pack] if pack else ["research"]
    tools = capabilities.get("tools")
    if tools is None:
        tools = data.get("tools") or []

    agent = Agent.new(
        name=name,
        display_name=display_name,
        role=role,
        description=str(data.get("description") or data.get("goal") or "").strip(),
        instructions=str(
            charter.get("instructions")
            or data.get("instructions")
            or data.get("custom_instructions")
            or data.get("system_prompt")
            or ""
        ).strip(),
        personality=str(
            charter.get("personality")
            or data.get("personality")
            or data.get("personality_style")
            or ""
        ).strip(),
        success_criteria=str(
            charter.get("success_criteria") or data.get("success_criteria") or ""
        ).strip(),
        provider=provider,
        model=model_name,
        effort=effort,
        fallback=fallback,
        autonomy=autonomy,
        tool_packs=[str(item) for item in (packs or []) if str(item).strip()] or ["research"],
        tools=[str(item) for item in (tools or []) if str(item).strip()],
        skills=[
            str(item)
            for item in (capabilities.get("skills") or data.get("skills") or [])
            if str(item).strip()
        ],
        workspace_dir=str(workspace.get("dir") or data.get("workspace_dir") or "").strip(),
        avatar=_as_dict(data.get("avatar")) or {"type": "bot"},
    )
    agent.hidden_at = str(data.get("hidden_at") or "")
    agent.section_id = str(data.get("section_id") or "")
    agent.model.account_id = str(model.get("account_id") or data.get("account_id") or "")
    agent.remote_roles = {
        str(key): str(value) for key, value in _as_dict(data.get("remote_roles")).items()
    }
    agent.capabilities.mcp_servers = [
        str(item)
        for item in (capabilities.get("mcp_servers") or data.get("mcp_servers") or [])
        if str(item).strip()
    ]
    agent.capabilities.knowledge_scope = _as_dict(
        capabilities.get("knowledge_scope") or data.get("knowledge_scope")
    )
    agent.capabilities.desk_profile = str(
        capabilities.get("desk_profile") or data.get("browser_profile") or "shared"
    )
    agent.policy.rules = [
        dict(item)
        for item in (policy.get("rules") or data.get("rules") or [])
        if isinstance(item, dict)
    ]
    agent.policy.budgets = _as_dict(policy.get("budgets") or data.get("budgets"))
    agent.policy.quiet_hours = _as_dict(policy.get("quiet_hours") or data.get("quiet_hours"))
    try:
        agent.policy.max_concurrent = max(
            1,
            min(
                int(
                    policy.get("max_concurrent")
                    or data.get("max_concurrent")
                    or data.get("max_concurrent_runs")
                    or 1
                ),
                8,
            ),
        )
    except (TypeError, ValueError):
        agent.policy.max_concurrent = 1
    agent.workspace.project_id = str(
        workspace.get("project_id") or data.get("project_id") or ""
    ).strip()
    agent.memory_scope = str(
        data.get("memory_scope") or data.get("memory_mode") or agent.memory_scope
    ).strip()
    return agent


def readiness(agent: Agent) -> dict[str, Any]:
    issues: list[str] = []
    warnings: list[str] = []
    client = get_provider(agent.model.provider)
    provider_info: dict[str, Any] = {
        "id": agent.model.provider,
        "available": client is not None,
        "error": "" if client is not None else "not available",
    }
    if client is None:
        issues.append(f"Provider '{agent.model.provider}' is not available.")
    else:
        provider_info["capabilities"] = client.capabilities.as_dict()
    if not agent.model.model:
        issues.append("Choose a model for this agent.")
    if client is not None:
        caps = client.capabilities
        if agent.capabilities.tool_packs and not caps.tools:
            issues.append(f"Provider '{agent.model.provider}' cannot call tools.")
        if not caps.streaming:
            warnings.append("This provider does not stream tokens.")
    if not agent.charter.instructions:
        warnings.append("Add instructions so the agent knows how it should work.")
    return {
        "ready": not issues,
        "issues": issues,
        "warnings": warnings,
        "provider": provider_info,
    }


def create_agent(payload: dict[str, Any]) -> Agent:
    agent = agent_from_payload(payload)
    status = str(payload.get("status") or "").strip()
    if status:
        try:
            agent.status = AgentStatus(status)
        except ValueError as exc:
            raise ValidationError(f"Unknown status: {status}") from exc
    archived_at = str(payload.get("archived_at") or "").strip()
    if archived_at:
        agent.archived_at = archived_at
    agent_store.create_agent(agent)
    _publish_sync(ev.AGENT_CREATED, {"agent_id": agent.id, "name": agent.name})
    return agent


def get_agent(agent_id: str) -> Agent:
    agent = agent_store.get_agent(agent_id)
    if agent is None:
        raise NotFoundError(f"Agent not found: {agent_id}")
    return agent


def update_agent(agent_id: str, payload: dict[str, Any]) -> Agent:
    existing = get_agent(agent_id)
    data = _as_dict(payload)

    for key in ("display_name", "role", "description", "memory_scope", "section_id"):
        if key in data:
            setattr(existing, key, str(data.get(key) or ""))
    if "hidden_at" in data:
        existing.hidden_at = str(data.get("hidden_at") or "")
    if "remote_roles" in data:
        existing.remote_roles = {
            str(key): str(value) for key, value in _as_dict(data.get("remote_roles")).items()
        }
    if "name" in data:
        existing.name = validate_name(str(data.get("name") or ""))
    if "avatar" in data:
        existing.avatar = _as_dict(data.get("avatar")) or {"type": "bot"}
    if "status" in data:
        try:
            existing.status = AgentStatus(str(data.get("status")))
        except ValueError as exc:
            raise ValidationError(f"Unknown status: {data.get('status')}") from exc

    charter = _as_dict(data.get("charter"))
    for field_name in ("instructions", "personality", "success_criteria"):
        value = charter.get(field_name, data.get(field_name))
        if value is not None:
            setattr(existing.charter, field_name, str(value))

    model = _as_dict(data.get("model"))
    if model:
        existing.model = AgentModel.from_dict({**existing.model.to_dict(), **model})
    if "provider" in data:
        existing.model.provider = str(data.get("provider") or existing.model.provider)
    if "model" in data and not isinstance(data.get("model"), dict):
        existing.model.model = str(data.get("model") or "")
    if "reasoning_effort" in data:
        existing.model.effort = str(data.get("reasoning_effort") or "auto")

    capabilities = _as_dict(data.get("capabilities"))
    if capabilities:
        existing.capabilities = AgentCapabilities.from_dict(
            {**existing.capabilities.to_dict(), **capabilities}
        )
    if "tool_pack" in data:
        pack = str(data.get("tool_pack") or "")
        existing.capabilities.tool_packs = [pack] if pack else []
    if "tools" in data:
        existing.capabilities.tools = [str(item) for item in (data.get("tools") or [])]
    if "skills" in data:
        existing.capabilities.skills = [str(item) for item in (data.get("skills") or [])]

    policy = _as_dict(data.get("policy"))
    if policy:
        merged = {**existing.policy.to_dict(), **policy}
        merged["autonomy"] = _normalise_autonomy(merged.get("autonomy"))
        existing.policy = AgentPolicy.from_dict(merged)
    if "autonomy" in data or "autonomy_level" in data:
        existing.policy.autonomy = _normalise_autonomy(
            data.get("autonomy") or data.get("autonomy_level")
        )

    workspace = _as_dict(data.get("workspace"))
    if workspace:
        existing.workspace = AgentWorkspace.from_dict({**existing.workspace.to_dict(), **workspace})
    if "workspace_dir" in data:
        existing.workspace.dir = str(data.get("workspace_dir") or "")

    agent_store.update_agent(existing)
    _publish_sync(ev.AGENT_UPDATED, {"agent_id": existing.id, "fields": sorted(data)})
    return existing


def hide_agent(agent_id: str) -> Agent:
    from palimind.agent_os.domain.models import utc_now

    agent = get_agent(agent_id)
    agent.hidden_at = utc_now()
    agent_store.update_agent(agent)
    _publish_sync(ev.AGENT_UPDATED, {"agent_id": agent.id, "fields": ["hidden_at"]})
    return agent


def unhide_agent(agent_id: str) -> Agent:
    agent = get_agent(agent_id)
    agent.hidden_at = ""
    agent_store.update_agent(agent)
    _publish_sync(ev.AGENT_UPDATED, {"agent_id": agent.id, "fields": ["hidden_at"]})
    return agent


def list_hidden() -> list[dict[str, Any]]:
    return [
        agent_summary(agent)
        for agent in agent_store.list_agents(include_hidden=True)
        if agent.hidden_at
    ]


def tool_list_agents() -> list[dict[str, Any]]:
    return [
        {
            "id": agent.id,
            "name": agent.name,
            "title": agent.role,
            "description": agent.description,
            "status": agent.status.value,
            "hidden": bool(agent.hidden_at),
            "packs": list(agent.capabilities.tool_packs),
        }
        for agent in agent_store.list_agents(include_hidden=False)
    ]


def tool_read_agent(agent_id: str) -> dict[str, Any]:
    agent = get_agent(agent_id)
    data = agent_summary(agent)
    return {
        key: data.get(key)
        for key in (
            "id",
            "name",
            "display_name",
            "role",
            "description",
            "charter",
            "model",
            "capabilities",
            "policy",
            "hidden_at",
            "section_id",
        )
    }


def _restricted_packs(caller: Agent, packs: list[str]) -> list[str]:
    caller_packs = {str(item) for item in caller.capabilities.tool_packs}
    if "auto" in caller_packs:
        return packs or ["research"]
    requested = [pack for pack in packs if pack in caller_packs]
    return requested or ["research"]


def tool_create_agent(caller: Agent, payload: dict[str, Any]) -> dict[str, Any]:
    """Create an agent without letting the caller widen its own capabilities."""
    packs = _restricted_packs(caller, [str(item) for item in payload.get("tool_packs") or []])
    autonomy = str(payload.get("autonomy") or "ask").lower()
    if autonomy in ("act", "high") and caller.policy.autonomy not in ("act", "high"):
        autonomy = "ask"
    created = create_agent(
        {
            "name": payload.get("name") or payload.get("display_name") or "teammate",
            "display_name": payload.get("display_name") or payload.get("name") or "",
            "role": payload.get("role") or payload.get("title") or "",
            "description": payload.get("description") or "",
            "instructions": payload.get("instructions") or "",
            "personality": payload.get("personality") or "",
            "success_criteria": payload.get("success_criteria") or "",
            "provider": payload.get("provider") or caller.model.provider,
            "model": payload.get("model") or caller.model.model,
            "autonomy": autonomy,
            "tool_packs": packs,
        }
    )
    return {"agent": tool_read_agent(created.id)}


def tool_update_agent(caller: Agent, payload: dict[str, Any]) -> dict[str, Any]:
    """Update profile fields only; access and provider widening stay user-only."""
    agent_id = str(payload.get("agent_id") or payload.get("id") or "").strip()
    if not agent_id:
        raise ValidationError("agent_id is required")
    target = get_agent(agent_id)
    # A teammate may edit its own profile and any agent it could already see.
    if target.hidden_at and target.id != caller.id:
        raise ValidationError("That agent is hidden")
    update: dict[str, Any] = {}
    for key in ("name", "display_name", "role", "description"):
        if key in payload and payload.get(key) is not None:
            update[key] = str(payload.get(key) or "")
    charter = dict(payload.get("charter") or {})
    for key in ("instructions", "personality", "success_criteria"):
        if key in payload and payload.get(key) is not None:
            charter[key] = str(payload.get(key) or "")
    if charter:
        update["charter"] = charter
    if not update:
        raise ValidationError("Nothing to update")
    updated = update_agent(agent_id, update)
    return {"agent": tool_read_agent(updated.id)}


def archive_agent(agent_id: str) -> Agent:
    agent = agent_store.archive_agent(agent_id)
    _publish_sync(ev.AGENT_ARCHIVED, {"agent_id": agent.id})
    return agent


def restore_agent(agent_id: str) -> Agent:
    agent = agent_store.restore_agent(agent_id)
    _publish_sync(ev.AGENT_UPDATED, {"agent_id": agent.id, "fields": ["archived_at"]})
    return agent


def delete_agent(agent_id: str) -> bool:
    """Delete an agent and every related record it owns.

    Agent OS rows are removed in one transaction; shared-data tables, browser
    profile rows and legacy artifacts are cleaned best-effort so one stale
    store cannot block the deletion.
    """
    from palimind.agent_os.store import cleanup

    existed = agent_store.get_agent(agent_id) is not None
    if not existed:
        return False
    cleanup.purge_agent_records(agent_id)
    try:
        from palimind.agents import shared_data

        shared_data.drop_owned(agent_id)
    except Exception:  # noqa: BLE001 - shared data is optional
        pass
    try:
        from palimind.agents import browser_profiles

        browser_profiles.purge_agent(agent_id)
    except Exception:  # noqa: BLE001 - browser profiles are optional
        pass
    try:
        from palimind.agents.lifecycle import purge_agent_data

        purge_agent_data(agent_id)
    except Exception:  # noqa: BLE001 - legacy artifacts are optional
        pass
    _publish_sync(ev.AGENT_ARCHIVED, {"agent_id": agent_id, "deleted": True})
    return True


def list_agents(*, include_archived: bool = False) -> list[dict[str, Any]]:
    return [
        agent_summary(agent) for agent in agent_store.list_agents(include_archived=include_archived)
    ]


def agent_summary(agent: Agent) -> dict[str, Any]:
    latest = run_store.latest_run(agent.id)
    active = None
    for run in run_store.list_runs(agent.id, limit=5):
        if run.status.value == "running":
            active = run
            break
    chat_thread = thread_store.latest_thread(agent.id, kind=ThreadKind.CHAT)
    latest_thread = chat_thread or thread_store.latest_thread(agent.id)
    # The roster previews the one chat conversation, never a task/routine log.
    last_message = thread_store.latest_message(chat_thread.id) if chat_thread is not None else None
    goals = work_store.list_goals(agent_id=agent.id, status="active", limit=1)[0]
    active_task = work_store.active_task_for_agent(agent.id)
    if active_task is None:
        backlog = work_store.list_tasks(agent_id=agent.id, status="backlog,queued,review", limit=1)[
            0
        ]
        active_task = backlog[0] if backlog else None
    data = agent.to_dict()
    data.update(
        {
            "autonomy": agent.policy.autonomy,
            "active_goal": (
                {
                    "id": goals[0].id,
                    "title": goals[0].title,
                    "progress": work_store.goal_progress(goals[0].id),
                }
                if goals
                else None
            ),
            "current_task": (
                {
                    "id": active_task.id,
                    "title": active_task.title,
                    "run_id": active.id if active is not None else "",
                }
                if active_task is not None
                else (
                    {
                        "id": active.id,
                        "title": (active.input or "Working")[:80],
                        "run_id": active.id,
                    }
                    if active is not None
                    else None
                )
            ),
            "last_run_at": _epoch(latest.finished_at or latest.started_at) if latest else None,
            "next_run_at": None,
            "unread": 0,
            "pinned": False,
            "section": "",
            "thread_id": latest_thread.id if latest_thread is not None else "",
            "chat_thread_id": chat_thread.id if chat_thread is not None else "",
            "last_message": (
                {
                    "role": last_message.role,
                    "text": last_message.content[:180],
                    "at": last_message.created_at,
                }
                if last_message is not None
                else None
            ),
            "readiness": readiness(agent),
        }
    )
    return data


def home(agent_id: str) -> dict[str, Any]:
    from palimind.agent_os.domain.models import RunStatus
    from palimind.agent_os.services import read_models

    agent = get_agent(agent_id)
    runs = run_store.list_runs(agent_id, limit=50)
    active = next(
        (run for run in runs if run.status in (RunStatus.RUNNING, RunStatus.WAITING)),
        None,
    )
    completed = [run for run in runs if run.status is RunStatus.COMPLETED][:10]

    now: dict[str, Any] = {
        "task": None,
        "run": None,
        "plan": [],
        "step": "Ready for work" if agent.status.value == "idle" else agent.status.value,
        "usage": {},
        "controls": {
            "stop": False,
            "steer": False,
            "desk": bool(agent.capabilities.desk_profile),
        },
    }
    if active is not None:
        plan = [
            {
                "label": str(item.get("label") or item.get("tool") or ""),
                "status": str(item.get("status") or "done"),
                "kind": str(item.get("type") or ""),
            }
            for item in active.trace[-20:]
            if item.get("label") or item.get("tool")
        ]
        active_review = review_store.pending_for_run(active.id)
        now = {
            "task": {"id": active.task_id, "title": active.input[:120]},
            "run": active.to_dict(),
            "plan": plan,
            "step": read_models.run_step(active),
            "usage": active.usage,
            "controls": {
                "stop": active.status in (RunStatus.RUNNING, RunStatus.WAITING),
                "steer": False,
                "desk": bool(agent.capabilities.desk_profile),
            },
            "waiting_review": (
                read_models.review_view(active_review) if active_review is not None else None
            ),
        }

    activity: list[dict[str, Any]] = []
    for run in runs[:12]:
        items = read_models.activity_for_run(run)
        if not items:
            items = [
                {
                    "at": run.finished_at or run.started_at or run.created_at,
                    "kind": "run",
                    "label": (run.output or run.input or "Run")[:120],
                    "status": run.status.value,
                    "run_id": run.id,
                }
            ]
        activity.extend(items)
    for task in work_store.list_tasks(agent_id=agent.id, limit=10)[0]:
        activity.append(
            {
                "at": task.updated_at,
                "kind": "task",
                "label": f"{task.title} · {task.status.value}",
                "status": task.status.value,
                "run_id": "",
            }
        )
    activity.sort(key=lambda item: str(item.get("at") or ""), reverse=True)

    goals = [
        {
            **goal.to_dict(),
            "progress": work_store.goal_progress(goal.id),
            "counts": work_store.goal_counts(goal.id),
        }
        for goal in work_store.list_goals_for_agent(agent.id, limit=50)
    ]

    outcomes: list[dict[str, Any]] = []
    seen_runs: set[str] = set()
    for task in work_store.list_tasks(agent_id=agent.id, status="review", limit=10)[0]:
        task_runs = run_store.list_runs(agent_id=agent.id, task_id=task.id, limit=1)
        if task_runs and task_runs[0].id not in seen_runs:
            seen_runs.add(task_runs[0].id)
            outcomes.append(read_models.outcome_view(task_runs[0]))
    for run in completed:
        if run.id not in seen_runs:
            outcomes.append(read_models.outcome_view(run))
    outcomes.sort(key=lambda item: str(item.get("finished_at") or ""), reverse=True)

    memory_items = [item.to_dict() for item in memory_store.list_memory(agent.id, limit=30)]

    try:
        from palimind.agent_os.services import triggers as trigger_service

        schedule = [
            {
                "trigger_id": item["id"],
                "label": item.get("label") or item.get("template") or item.get("schedule") or "",
                "schedule": item.get("schedule") or "",
                "schedule_label": item.get("schedule_label") or "",
                "next_fire_at": item.get("next_fire_at"),
                "kind": item.get("kind") or "schedule",
                "enabled": bool(item.get("enabled")),
            }
            for item in trigger_service.list_triggers(agent.id)
        ]
    except Exception:  # noqa: BLE001
        schedule = []

    return {
        "agent": agent.to_dict(),
        "readiness": readiness(agent),
        "now": now,
        "goals": goals,
        "outcomes": outcomes[:12],
        "activity": activity[:30],
        "schedule": schedule,
        "memory": memory_items,
        "workspace": read_models.workspace_view(agent),
        "capabilities": {
            "tools": tool_inventory(agent),
            "skills": list(agent.capabilities.skills),
            "mcp_servers": list(agent.capabilities.mcp_servers),
        },
        "threads": [thread.to_dict() for thread in thread_store.list_threads(agent_id)],
    }


def ensure_workspace(agent: Agent) -> Path:
    raw = str(agent.workspace.dir or "").strip()
    path = (
        Path(raw).expanduser() if raw else Path.home() / ".palimind" / "agent_workspaces" / agent.id
    )
    path.mkdir(parents=True, exist_ok=True)
    return path


def _publish_sync(event_type: str, data: dict[str, Any]) -> None:
    try:
        ev.publish_sync(event_type, data)
    except Exception:  # noqa: BLE001 - events are best-effort for CRUD
        pass


__all__ = [
    "agent_from_payload",
    "agent_summary",
    "archive_agent",
    "create_agent",
    "delete_agent",
    "ensure_workspace",
    "get_agent",
    "home",
    "ids",
    "list_agents",
    "readiness",
    "restore_agent",
    "slugify",
    "update_agent",
    "validate_name",
]
