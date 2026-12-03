"""Request/response models for the v2 API.

Agent configuration is intentionally progressive: the top-level fields are
typed here and nested sections accept the same shape the domain model uses.
Unknown keys are passed through to the service so the API can grow without a
breaking DTO change.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class AgentSectionIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    instructions: str = ""
    personality: str = ""
    success_criteria: str = ""


class ModelSectionIn(BaseModel):
    model_config = ConfigDict(extra="allow", protected_namespaces=())
    provider: str = "ollama"
    model: str = ""
    effort: str = "auto"
    fallback: list[dict[str, Any]] = Field(default_factory=list)


class CapabilitiesSectionIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    tool_packs: list[str] = Field(default_factory=lambda: ["research"])
    tools: list[str] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    mcp_servers: list[str] = Field(default_factory=list)
    knowledge_scope: dict[str, Any] = Field(default_factory=dict)
    desk_profile: str = "shared"


class PolicySectionIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    autonomy: str = "ask"
    rules: list[dict[str, Any]] = Field(default_factory=list)
    budgets: dict[str, Any] = Field(default_factory=dict)
    quiet_hours: dict[str, Any] = Field(default_factory=dict)
    max_concurrent: int = 1


class WorkspaceSectionIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    dir: str = ""
    project_id: str = ""


class AgentCreateIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str = ""
    display_name: str = ""
    role: str = ""
    description: str = ""
    avatar: dict[str, Any] = Field(default_factory=dict)
    charter: AgentSectionIn | None = None
    model: ModelSectionIn | None = None
    capabilities: CapabilitiesSectionIn | None = None
    policy: PolicySectionIn | None = None
    workspace: WorkspaceSectionIn | None = None
    instructions: str = ""
    provider: str = ""
    autonomy: str = ""


class AgentUpdateIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str | None = None
    display_name: str | None = None
    role: str | None = None
    description: str | None = None
    avatar: dict[str, Any] | None = None
    charter: AgentSectionIn | None = None
    model: ModelSectionIn | None = None
    capabilities: CapabilitiesSectionIn | None = None
    policy: PolicySectionIn | None = None
    workspace: WorkspaceSectionIn | None = None
    status: str | None = None
    instructions: str | None = None
    provider: str | None = None
    autonomy: str | None = None


class ThreadCreateIn(BaseModel):
    title: str = ""
    kind: str = "chat"


class MessageIn(BaseModel):
    text: str
    thread_id: str = ""
    reply_to: str = ""


class LegacyImportIn(BaseModel):
    dry_run: bool = True
    update_existing: bool = False


class ReviewDecisionIn(BaseModel):
    scope: str = "once"
    decision: str = ""
    preference: str = ""
    args: dict[str, Any] | None = None


class ReviewAnswerIn(BaseModel):
    answer: str


class GoalCreateIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    title: str
    intent: str = ""
    success_criteria: str = ""
    cadence: str = "none"
    schedule: str = ""
    autonomy: str = "ask"
    budget: dict[str, Any] = Field(default_factory=dict)


class GoalUpdateIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    title: str | None = None
    intent: str | None = None
    success_criteria: str | None = None
    cadence: str | None = None
    schedule: str | None = None
    autonomy: str | None = None
    budget: dict[str, Any] | None = None
    next_review_at: str | None = None


class TaskCreateIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    title: str
    brief: str = ""
    goal_id: str = ""
    origin: str = "user"
    priority: int = 0
    due_at: str | None = None
    status: str = "backlog"
    metadata: dict[str, Any] = Field(default_factory=dict)


class TaskUpdateIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    title: str | None = None
    brief: str | None = None
    goal_id: str | None = None
    priority: int | None = None
    due_at: str | None = None
    status: str | None = None
    metadata: dict[str, Any] | None = None


class ReassignIn(BaseModel):
    agent_id: str


class PolicyUpdateIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    autonomy: str | None = None
    budgets: dict[str, Any] | None = None
    quiet_hours: dict[str, Any] | None = None
    max_concurrent: int | None = None
    matrix: list[dict[str, Any]] | None = None


class PolicyRuleIn(BaseModel):
    action_class: str
    decision: str
    resource_pattern: str = ""
    scope: str = "agent"
    conditions: dict[str, Any] = Field(default_factory=dict)


class TriggerCreateIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    target_type: str = "agent"
    target_id: str = ""
    kind: str = "schedule"
    schedule: str = ""
    template: str = ""
    filter: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True
    quiet_hours: dict[str, Any] = Field(default_factory=dict)
    missed_run_policy: str = "skip"


class TriggerUpdateIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    kind: str | None = None
    schedule: str | None = None
    template: str | None = None
    filter: dict[str, Any] | None = None
    enabled: bool | None = None
    quiet_hours: dict[str, Any] | None = None
    missed_run_policy: str | None = None


class EventEmitIn(BaseModel):
    event_type: str
    event_id: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class DeskActionIn(BaseModel):
    kind: str = "desk"
    action: str = ""
    target: str = ""
    detail: str = ""
    args: dict[str, Any] = Field(default_factory=dict)


class TeachStartIn(BaseModel):
    title: str = ""


class TeachUpdateIn(BaseModel):
    title: str | None = None
    draft: dict[str, Any] | None = None


class TeachReplayIn(BaseModel):
    dry_run: bool = False


def dump(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(exclude_none=True, exclude_unset=True)
