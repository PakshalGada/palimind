"""The Agent OS domain model.

These objects are pure data.  They validate shape (types and enum membership)
and serialize to JSON-ready dicts; they do not touch SQLite, providers or the
network.  Store and service modules are responsible for transitions and
persistence.

The canonical work graph is::

    Agent -> Goal -> Task -> Run -> Review

Chat is a thread; a thread message may create a task, but a run always belongs
to a task.  Phase 1 keeps the full model in place while implementing the agent,
thread, run and chat slice end to end.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum, StrEnum
from typing import Any

from palimind.agent_os.domain import ids


def utc_now() -> str:
    """ISO-8601 UTC with a trailing Z, second precision."""
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _enum(value: Any, cls: type[Enum], default: Any) -> Any:
    if isinstance(value, cls):
        return value
    text = str(value or "").strip().lower()
    for item in cls:
        if item.value == text:
            return item
    return default


def _str(value: Any, default: str = "") -> str:
    return str(value) if value is not None and not isinstance(value, (dict, list)) else default


def _list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


# ── enums ────────────────────────────────────────────────────────────────


class AgentStatus(StrEnum):
    IDLE = "idle"
    WORKING = "working"
    WAITING = "waiting"
    PAUSED = "paused"
    DISABLED = "disabled"
    ERROR = "error"


class GoalStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"


class TaskStatus(StrEnum):
    BACKLOG = "backlog"
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    REVIEW = "review"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TaskOrigin(StrEnum):
    USER = "user"
    TRIGGER = "trigger"
    AGENT = "agent"
    CHANNEL = "channel"
    ROUTINE = "routine"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ReviewKind(StrEnum):
    APPROVAL = "approval"
    OUTCOME = "outcome"
    QUESTION = "question"
    TAKEOVER = "takeover"


class ReviewStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    CHANGES = "changes"
    BLOCKED = "blocked"


class TriggerTarget(StrEnum):
    AGENT = "agent"
    GOAL = "goal"
    TASK = "task"
    GROUP = "group"


class TriggerKind(StrEnum):
    SCHEDULE = "schedule"
    WATCHER = "watcher"
    WEBHOOK = "webhook"
    EVENT = "event"
    MANUAL = "manual"


class GroupKind(StrEnum):
    TEAM = "team"
    CHANNEL = "channel"


class ThreadKind(StrEnum):
    CHAT = "chat"
    TASK = "task"
    CHANNEL = "channel"
    ROUTINE = "routine"


class PolicyAction(StrEnum):
    READ_LOCAL = "read_local"
    WRITE_LOCAL = "write_local"
    EXEC_LOCAL = "exec_local"
    NETWORK_READ = "network_read"
    NETWORK_WRITE = "network_write"
    EXTERNAL_SEND = "external_send"
    SPEND = "spend"
    DESKTOP_OBSERVE = "desktop_observe"
    DESKTOP_CONTROL = "desktop_control"
    DELETE = "delete"


class PolicyDecision(StrEnum):
    ALLOW = "allow"
    ASK = "ask"
    BLOCK = "block"


class MemoryScope(StrEnum):
    AGENT = "agent"
    PROJECT = "project"
    GLOBAL = "global"


class MemoryType(StrEnum):
    FACT = "fact"
    PREFERENCE = "preference"
    DECISION = "decision"
    PROJECT = "project"
    CONTACT = "contact"


# ── agent configuration ──────────────────────────────────────────────────


@dataclass
class AgentCharter:
    instructions: str = ""
    personality: str = ""
    success_criteria: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "instructions": self.instructions,
            "personality": self.personality,
            "success_criteria": self.success_criteria,
        }

    @classmethod
    def from_dict(cls, data: Any) -> AgentCharter:
        data = _dict(data)
        return cls(
            instructions=_str(data.get("instructions")),
            personality=_str(data.get("personality")),
            success_criteria=_str(data.get("success_criteria")),
        )


@dataclass
class AgentModel:
    provider: str = "ollama"
    model: str = ""
    effort: str = "auto"
    account_id: str = ""
    fallback: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "effort": self.effort,
            "account_id": self.account_id,
            "fallback": [dict(item) for item in self.fallback],
        }

    @classmethod
    def from_dict(cls, data: Any) -> AgentModel:
        data = _dict(data)
        fallback = [dict(item) for item in _list(data.get("fallback")) if isinstance(item, dict)]
        return cls(
            provider=_str(data.get("provider"), "ollama") or "ollama",
            model=_str(data.get("model")),
            effort=_str(data.get("effort"), "auto") or "auto",
            account_id=_str(data.get("account_id")),
            fallback=fallback,
        )


@dataclass
class AgentCapabilities:
    tool_packs: list[str] = field(default_factory=lambda: ["research"])
    tools: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    mcp_servers: list[str] = field(default_factory=list)
    knowledge_scope: dict[str, Any] = field(default_factory=dict)
    desk_profile: str = "shared"

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_packs": list(self.tool_packs),
            "tools": list(self.tools),
            "skills": list(self.skills),
            "mcp_servers": list(self.mcp_servers),
            "knowledge_scope": dict(self.knowledge_scope),
            "desk_profile": self.desk_profile,
        }

    @classmethod
    def from_dict(cls, data: Any) -> AgentCapabilities:
        data = _dict(data)
        packs = [str(x) for x in _list(data.get("tool_packs")) if str(x).strip()]
        return cls(
            tool_packs=packs or ["research"],
            tools=[str(x) for x in _list(data.get("tools")) if str(x).strip()],
            skills=[str(x) for x in _list(data.get("skills")) if str(x).strip()],
            mcp_servers=[str(x) for x in _list(data.get("mcp_servers")) if str(x).strip()],
            knowledge_scope=_dict(data.get("knowledge_scope")),
            desk_profile=_str(data.get("desk_profile"), "shared") or "shared",
        )


@dataclass
class AgentPolicy:
    # ask | act.  "ask" means risky tools are denied until a human decision
    # exists; phase 1 has no approval surface yet, so it fails closed.
    autonomy: str = "ask"
    rules: list[dict[str, Any]] = field(default_factory=list)
    budgets: dict[str, Any] = field(default_factory=dict)
    quiet_hours: dict[str, Any] = field(default_factory=dict)
    max_concurrent: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "autonomy": self.autonomy,
            "rules": [dict(item) for item in self.rules],
            "budgets": dict(self.budgets),
            "quiet_hours": dict(self.quiet_hours),
            "max_concurrent": self.max_concurrent,
        }

    @classmethod
    def from_dict(cls, data: Any) -> AgentPolicy:
        data = _dict(data)
        autonomy = _str(data.get("autonomy"), "ask").lower()
        if autonomy not in ("ask", "act", "semi", "supervised", "high", "off"):
            autonomy = "ask"
        try:
            max_concurrent = int(data.get("max_concurrent", 1) or 1)
        except (TypeError, ValueError):
            max_concurrent = 1
        return cls(
            autonomy=autonomy,
            rules=[dict(item) for item in _list(data.get("rules")) if isinstance(item, dict)],
            budgets=_dict(data.get("budgets")),
            quiet_hours=_dict(data.get("quiet_hours")),
            max_concurrent=max(1, min(max_concurrent, 8)),
        )


@dataclass
class AgentWorkspace:
    dir: str = ""
    project_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"dir": self.dir, "project_id": self.project_id}

    @classmethod
    def from_dict(cls, data: Any) -> AgentWorkspace:
        data = _dict(data)
        return cls(dir=_str(data.get("dir")), project_id=_str(data.get("project_id")))


@dataclass
class Agent:
    id: str
    name: str
    display_name: str = ""
    role: str = ""
    description: str = ""
    avatar: dict[str, Any] = field(default_factory=lambda: {"type": "bot"})
    status: AgentStatus = AgentStatus.IDLE
    charter: AgentCharter = field(default_factory=AgentCharter)
    model: AgentModel = field(default_factory=AgentModel)
    capabilities: AgentCapabilities = field(default_factory=AgentCapabilities)
    policy: AgentPolicy = field(default_factory=AgentPolicy)
    workspace: AgentWorkspace = field(default_factory=AgentWorkspace)
    memory_scope: str = "agent"
    hidden_at: str = ""
    section_id: str = ""
    remote_roles: dict[str, str] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)
    archived_at: str | None = None
    schema_version: int = 1

    @property
    def label(self) -> str:
        return self.display_name or self.name

    @classmethod
    def new(
        cls,
        *,
        name: str,
        display_name: str = "",
        role: str = "",
        description: str = "",
        instructions: str = "",
        personality: str = "",
        success_criteria: str = "",
        provider: str = "ollama",
        model: str = "",
        effort: str = "auto",
        fallback: list[dict[str, Any]] | None = None,
        autonomy: str = "ask",
        tool_packs: list[str] | None = None,
        tools: list[str] | None = None,
        skills: list[str] | None = None,
        workspace_dir: str = "",
        avatar: dict[str, Any] | None = None,
    ) -> Agent:
        now = utc_now()
        return cls(
            id=ids.agent_id(),
            name=name,
            display_name=display_name or name,
            role=role,
            description=description,
            avatar=dict(avatar or {"type": "bot"}),
            status=AgentStatus.IDLE,
            charter=AgentCharter(instructions, personality, success_criteria),
            model=AgentModel(
                provider=provider or "ollama",
                model=model,
                effort=effort or "auto",
                fallback=[dict(item) for item in (fallback or []) if isinstance(item, dict)],
            ),
            capabilities=AgentCapabilities(
                tool_packs=list(tool_packs or ["research"]),
                tools=list(tools or []),
                skills=list(skills or []),
            ),
            policy=AgentPolicy(autonomy=autonomy or "ask"),
            workspace=AgentWorkspace(dir=workspace_dir),
            created_at=now,
            updated_at=now,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "display_name": self.display_name,
            "role": self.role,
            "description": self.description,
            "avatar": dict(self.avatar),
            "status": self.status.value,
            "charter": self.charter.to_dict(),
            "model": self.model.to_dict(),
            "capabilities": self.capabilities.to_dict(),
            "policy": self.policy.to_dict(),
            "workspace": self.workspace.to_dict(),
            "memory_scope": self.memory_scope,
            "hidden_at": self.hidden_at,
            "section_id": self.section_id,
            "remote_roles": dict(self.remote_roles),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "archived_at": self.archived_at,
            "schema_version": self.schema_version,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Agent:
        data = dict(data or {})
        return cls(
            id=_str(data.get("id")) or ids.agent_id(),
            name=_str(data.get("name")),
            display_name=_str(data.get("display_name")),
            role=_str(data.get("role")),
            description=_str(data.get("description")),
            avatar=_dict(data.get("avatar")) or {"type": "bot"},
            status=_enum(data.get("status"), AgentStatus, AgentStatus.IDLE),
            charter=AgentCharter.from_dict(data.get("charter")),
            model=AgentModel.from_dict(data.get("model")),
            capabilities=AgentCapabilities.from_dict(data.get("capabilities")),
            policy=AgentPolicy.from_dict(data.get("policy")),
            workspace=AgentWorkspace.from_dict(data.get("workspace")),
            memory_scope=_str(data.get("memory_scope"), "agent") or "agent",
            hidden_at=_str(data.get("hidden_at")),
            section_id=_str(data.get("section_id")),
            remote_roles={
                str(key): str(value)
                for key, value in _dict(data.get("remote_roles")).items()
            },
            created_at=_str(data.get("created_at")) or utc_now(),
            updated_at=_str(data.get("updated_at")) or utc_now(),
            archived_at=_str(data.get("archived_at")) or None,
            schema_version=int(data.get("schema_version") or 1),
        )


# ── goals and tasks ──────────────────────────────────────────────────────


@dataclass
class Goal:
    id: str
    agent_id: str
    title: str
    intent: str = ""
    success_criteria: str = ""
    status: GoalStatus = GoalStatus.ACTIVE
    cadence: str = "none"
    schedule: str = ""
    trigger_id: str = ""
    autonomy: str = "ask"
    budget: dict[str, Any] = field(default_factory=dict)
    progress: int = 0
    next_review_at: str | None = None
    created_at: str = field(default_factory=utc_now)
    closed_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "agent_id": self.agent_id,
            "title": self.title,
            "intent": self.intent,
            "success_criteria": self.success_criteria,
            "status": self.status.value,
            "cadence": self.cadence,
            "schedule": self.schedule,
            "trigger_id": self.trigger_id,
            "autonomy": self.autonomy,
            "budget": dict(self.budget),
            "progress": self.progress,
            "next_review_at": self.next_review_at,
            "created_at": self.created_at,
            "closed_at": self.closed_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Goal:
        data = dict(data or {})
        return cls(
            id=_str(data.get("id")) or ids.goal_id(),
            agent_id=_str(data.get("agent_id")),
            title=_str(data.get("title")),
            intent=_str(data.get("intent")),
            success_criteria=_str(data.get("success_criteria")),
            status=_enum(data.get("status"), GoalStatus, GoalStatus.ACTIVE),
            cadence=_str(data.get("cadence"), "none") or "none",
            schedule=_str(data.get("schedule")),
            trigger_id=_str(data.get("trigger_id")),
            autonomy=_str(data.get("autonomy"), "ask") or "ask",
            budget=_dict(data.get("budget")),
            progress=max(0, min(int(data.get("progress") or 0), 100)),
            next_review_at=_str(data.get("next_review_at")) or None,
            created_at=_str(data.get("created_at")) or utc_now(),
            closed_at=_str(data.get("closed_at")) or None,
        )


@dataclass
class Task:
    id: str
    agent_id: str
    title: str
    brief: str = ""
    goal_id: str = ""
    group_id: str = ""
    status: TaskStatus = TaskStatus.BACKLOG
    priority: int = 0
    origin: TaskOrigin = TaskOrigin.USER
    parent_task_id: str = ""
    thread_id: str = ""
    due_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    error: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "agent_id": self.agent_id,
            "title": self.title,
            "brief": self.brief,
            "goal_id": self.goal_id,
            "group_id": self.group_id,
            "status": self.status.value,
            "priority": self.priority,
            "origin": self.origin.value,
            "parent_task_id": self.parent_task_id,
            "thread_id": self.thread_id,
            "due_at": self.due_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error,
            "metadata": dict(self.metadata),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Task:
        data = dict(data or {})
        return cls(
            id=_str(data.get("id")) or ids.task_id(),
            agent_id=_str(data.get("agent_id")),
            title=_str(data.get("title")),
            brief=_str(data.get("brief")),
            goal_id=_str(data.get("goal_id")),
            group_id=_str(data.get("group_id")),
            status=_enum(data.get("status"), TaskStatus, TaskStatus.BACKLOG),
            priority=int(data.get("priority") or 0),
            origin=_enum(data.get("origin"), TaskOrigin, TaskOrigin.USER),
            parent_task_id=_str(data.get("parent_task_id")),
            thread_id=_str(data.get("thread_id")),
            due_at=_str(data.get("due_at")) or None,
            started_at=_str(data.get("started_at")) or None,
            finished_at=_str(data.get("finished_at")) or None,
            error=_str(data.get("error")),
            metadata=_dict(data.get("metadata")),
            created_at=_str(data.get("created_at")) or utc_now(),
            updated_at=_str(data.get("updated_at")) or utc_now(),
        )


# ── runs and reviews ─────────────────────────────────────────────────────


@dataclass
class Run:
    id: str
    agent_id: str
    task_id: str = ""
    thread_id: str = ""
    provider: str = ""
    model: str = ""
    status: RunStatus = RunStatus.QUEUED
    input: str = ""
    output: str = ""
    trace: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    error: str = ""
    started_at: str | None = None
    finished_at: str | None = None
    review_id: str = ""
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "agent_id": self.agent_id,
            "task_id": self.task_id,
            "thread_id": self.thread_id,
            "provider": self.provider,
            "model": self.model,
            "status": self.status.value,
            "input": self.input,
            "output": self.output,
            "trace": [dict(item) for item in self.trace],
            "usage": dict(self.usage),
            "artifacts": [dict(item) for item in self.artifacts],
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "review_id": self.review_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Run:
        data = dict(data or {})
        try:
            usage = _dict(data.get("usage"))
        except Exception:  # noqa: BLE001
            usage = {}
        return cls(
            id=_str(data.get("id")) or ids.run_id(),
            agent_id=_str(data.get("agent_id")),
            task_id=_str(data.get("task_id")),
            thread_id=_str(data.get("thread_id")),
            provider=_str(data.get("provider")),
            model=_str(data.get("model")),
            status=_enum(data.get("status"), RunStatus, RunStatus.QUEUED),
            input=_str(data.get("input")),
            output=_str(data.get("output")),
            trace=[dict(item) for item in _list(data.get("trace")) if isinstance(item, dict)],
            usage=usage,
            artifacts=[
                dict(item) for item in _list(data.get("artifacts")) if isinstance(item, dict)
            ],
            error=_str(data.get("error")),
            started_at=_str(data.get("started_at")) or None,
            finished_at=_str(data.get("finished_at")) or None,
            review_id=_str(data.get("review_id")),
            created_at=_str(data.get("created_at")) or utc_now(),
            updated_at=_str(data.get("updated_at")) or utc_now(),
        )


@dataclass
class Review:
    id: str
    run_id: str
    kind: ReviewKind = ReviewKind.OUTCOME
    title: str = ""
    summary: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    status: ReviewStatus = ReviewStatus.PENDING
    decision: str = ""
    decided_at: str | None = None
    decided_by: str = ""
    created_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "run_id": self.run_id,
            "kind": self.kind.value,
            "title": self.title,
            "summary": self.summary,
            "evidence": dict(self.evidence),
            "status": self.status.value,
            "decision": self.decision,
            "decided_at": self.decided_at,
            "decided_by": self.decided_by,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Review:
        data = dict(data or {})
        return cls(
            id=_str(data.get("id")) or ids.review_id(),
            run_id=_str(data.get("run_id")),
            kind=_enum(data.get("kind"), ReviewKind, ReviewKind.OUTCOME),
            title=_str(data.get("title")),
            summary=_str(data.get("summary")),
            evidence=_dict(data.get("evidence")),
            status=_enum(data.get("status"), ReviewStatus, ReviewStatus.PENDING),
            decision=_str(data.get("decision")),
            decided_at=_str(data.get("decided_at")) or None,
            decided_by=_str(data.get("decided_by")),
            created_at=_str(data.get("created_at")) or utc_now(),
        )


# ── triggers, policy, memory, groups ─────────────────────────────────────


@dataclass
class Trigger:
    id: str
    target_type: TriggerTarget
    target_id: str
    kind: TriggerKind = TriggerKind.SCHEDULE
    schedule: str = ""
    filter: dict[str, Any] = field(default_factory=dict)
    template: str = ""
    enabled: bool = True
    quiet_hours: dict[str, Any] = field(default_factory=dict)
    missed_run_policy: str = "skip"
    next_fire_at: str | None = None
    last_fire_at: str | None = None
    created_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "target_type": self.target_type.value,
            "target_id": self.target_id,
            "kind": self.kind.value,
            "schedule": self.schedule,
            "filter": dict(self.filter),
            "template": self.template,
            "enabled": self.enabled,
            "quiet_hours": dict(self.quiet_hours),
            "missed_run_policy": self.missed_run_policy,
            "next_fire_at": self.next_fire_at,
            "last_fire_at": self.last_fire_at,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Trigger:
        data = dict(data or {})
        return cls(
            id=_str(data.get("id")) or ids.trigger_id(),
            target_type=_enum(data.get("target_type"), TriggerTarget, TriggerTarget.AGENT),
            target_id=_str(data.get("target_id")),
            kind=_enum(data.get("kind"), TriggerKind, TriggerKind.SCHEDULE),
            schedule=_str(data.get("schedule")),
            filter=_dict(data.get("filter")),
            template=_str(data.get("template")),
            enabled=bool(data.get("enabled", True)),
            quiet_hours=_dict(data.get("quiet_hours")),
            missed_run_policy=_str(data.get("missed_run_policy"), "skip") or "skip",
            next_fire_at=_str(data.get("next_fire_at")) or None,
            last_fire_at=_str(data.get("last_fire_at")) or None,
            created_at=_str(data.get("created_at")) or utc_now(),
        )


@dataclass
class PolicyRule:
    id: str
    agent_id: str
    action_class: PolicyAction
    resource_pattern: str = ""
    decision: PolicyDecision = PolicyDecision.ASK
    scope: str = "agent"
    conditions: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "agent_id": self.agent_id,
            "action_class": self.action_class.value,
            "resource_pattern": self.resource_pattern,
            "decision": self.decision.value,
            "scope": self.scope,
            "conditions": dict(self.conditions),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PolicyRule:
        data = dict(data or {})
        return cls(
            id=_str(data.get("id")) or ids.policy_id(),
            agent_id=_str(data.get("agent_id")),
            action_class=_enum(data.get("action_class"), PolicyAction, PolicyAction.READ_LOCAL),
            resource_pattern=_str(data.get("resource_pattern")),
            decision=_enum(data.get("decision"), PolicyDecision, PolicyDecision.ASK),
            scope=_str(data.get("scope"), "agent") or "agent",
            conditions=_dict(data.get("conditions")),
            created_at=_str(data.get("created_at")) or utc_now(),
        )


@dataclass
class MemoryItem:
    id: str
    agent_id: str
    content: str
    scope: MemoryScope = MemoryScope.AGENT
    type: MemoryType = MemoryType.FACT
    source: str = ""
    confidence: float = 0.5
    status: str = "confirmed"
    last_used_at: str | None = None
    expires_at: str | None = None
    created_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "agent_id": self.agent_id,
            "content": self.content,
            "scope": self.scope.value,
            "type": self.type.value,
            "source": self.source,
            "confidence": self.confidence,
            "status": self.status,
            "last_used_at": self.last_used_at,
            "expires_at": self.expires_at,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MemoryItem:
        data = dict(data or {})
        try:
            confidence = float(data.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        return cls(
            id=_str(data.get("id")) or ids.memory_id(),
            agent_id=_str(data.get("agent_id")),
            content=_str(data.get("content")),
            scope=_enum(data.get("scope"), MemoryScope, MemoryScope.AGENT),
            type=_enum(data.get("type"), MemoryType, MemoryType.FACT),
            source=_str(data.get("source")),
            confidence=max(0.0, min(confidence, 1.0)),
            status=_str(data.get("status"), "confirmed") or "confirmed",
            last_used_at=_str(data.get("last_used_at")) or None,
            expires_at=_str(data.get("expires_at")) or None,
            created_at=_str(data.get("created_at")) or utc_now(),
        )


@dataclass
class Group:
    id: str
    kind: GroupKind
    name: str
    purpose: str = ""
    lead_agent_id: str = ""
    members: list[dict[str, Any]] = field(default_factory=list)
    status: str = "active"
    memory: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "name": self.name,
            "purpose": self.purpose,
            "lead_agent_id": self.lead_agent_id,
            "members": [dict(item) for item in self.members],
            "status": self.status,
            "memory": dict(self.memory),
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Group:
        data = dict(data or {})
        return cls(
            id=_str(data.get("id")) or ids.group_id(),
            kind=_enum(data.get("kind"), GroupKind, GroupKind.TEAM),
            name=_str(data.get("name")),
            purpose=_str(data.get("purpose")),
            lead_agent_id=_str(data.get("lead_agent_id")),
            members=[
                dict(item) for item in _list(data.get("members")) if isinstance(item, dict)
            ],
            status=_str(data.get("status"), "active") or "active",
            memory=_dict(data.get("memory")),
            created_at=_str(data.get("created_at")) or utc_now(),
        )


# ── threads and messages ─────────────────────────────────────────────────


@dataclass
class Thread:
    id: str
    agent_id: str
    group_id: str = ""
    kind: ThreadKind = ThreadKind.CHAT
    provider_session_id: str = ""
    title: str = ""
    status: str = "active"
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "agent_id": self.agent_id,
            "group_id": self.group_id,
            "kind": self.kind.value,
            "provider_session_id": self.provider_session_id,
            "title": self.title,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Thread:
        data = dict(data or {})
        return cls(
            id=_str(data.get("id")) or ids.thread_id(),
            agent_id=_str(data.get("agent_id")),
            group_id=_str(data.get("group_id")),
            kind=_enum(data.get("kind"), ThreadKind, ThreadKind.CHAT),
            provider_session_id=_str(data.get("provider_session_id")),
            title=_str(data.get("title")),
            status=_str(data.get("status"), "active") or "active",
            created_at=_str(data.get("created_at")) or utc_now(),
            updated_at=_str(data.get("updated_at")) or utc_now(),
        )


@dataclass
class Message:
    id: str
    thread_id: str
    author_kind: str = "user"
    author_id: str = ""
    role: str = "user"
    content: str = ""
    attachments: list[dict[str, Any]] = field(default_factory=list)
    task_id: str = ""
    reply_to: str = ""
    reactions: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now)
    edited_at: str | None = None
    deleted_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "thread_id": self.thread_id,
            "author_kind": self.author_kind,
            "author_id": self.author_id,
            "role": self.role,
            "content": self.content,
            "attachments": [dict(item) for item in self.attachments],
            "task_id": self.task_id,
            "reply_to": self.reply_to,
            "reactions": [dict(item) for item in self.reactions],
            "created_at": self.created_at,
            "edited_at": self.edited_at,
            "deleted_at": self.deleted_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Message:
        data = dict(data or {})
        return cls(
            id=_str(data.get("id")) or ids.message_id(),
            thread_id=_str(data.get("thread_id")),
            author_kind=_str(data.get("author_kind"), "user") or "user",
            author_id=_str(data.get("author_id")),
            role=_str(data.get("role"), "user") or "user",
            content=_str(data.get("content")),
            attachments=[
                dict(item) for item in _list(data.get("attachments")) if isinstance(item, dict)
            ],
            task_id=_str(data.get("task_id")),
            reply_to=_str(data.get("reply_to")),
            reactions=[
                dict(item) for item in _list(data.get("reactions")) if isinstance(item, dict)
            ],
            created_at=_str(data.get("created_at")) or utc_now(),
            edited_at=_str(data.get("edited_at")) or None,
            deleted_at=_str(data.get("deleted_at")) or None,
        )


def message_for_model(message: Message) -> dict[str, Any]:
    """Convert a stored message into a provider chat message.

    Attachments are passed as workspace paths and metadata; the agent reads
    them with its file tools rather than having bytes pasted into the prompt.
    """
    content = message.content
    if message.attachments:
        lines: list[str] = []
        for item in message.attachments:
            if not isinstance(item, dict):
                continue
            label = str(item.get("name") or item.get("filename") or "attachment")
            path = str(item.get("path") or item.get("url") or "")
            kind = str(item.get("kind") or item.get("type") or "")
            size = item.get("size")
            detail = " ".join(
                part for part in (kind, f"{size} bytes" if size else "", path) if part
            )
            lines.append(f"- {label}: {detail}".rstrip())
        if lines:
            content = f"{content}\n\nAttachments:\n" + "\n".join(lines)
    return {"role": message.role, "content": content}
