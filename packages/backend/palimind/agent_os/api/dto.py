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


class MultiRecipientIn(BaseModel):
    request_id: str
    parent_agent_id: str
    parent_thread_id: str = ""
    recipients: list[dict[str, str]] = Field(default_factory=list)


class TransferIn(BaseModel):
    url: str
    token: str
    agent_ids: list[str] = Field(default_factory=list)
    conflict: str = "rename"
    dry_run: bool = True
    include_memories: bool = True


class RuntimeUpdateIn(BaseModel):
    dry_run: bool = True


class ReactionIn(BaseModel):
    emoji: str
    actor_kind: str = "user"
    actor_id: str = "local-user"


class MessageIn(BaseModel):
    text: str
    thread_id: str = ""
    reply_to: str = ""
    attachments: list[dict[str, Any]] = Field(default_factory=list)
    client_message_id: str = ""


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
    group_id: str = ""
    parent_task_id: str = ""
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
    group_id: str | None = None
    parent_task_id: str | None = None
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


class RoutineFlowIn(BaseModel):
    target_agent_id: str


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


class SectionIn(BaseModel):
    name: str
    sort_order: int = 0


class SectionAssignIn(BaseModel):
    section_id: str = ""


class ProviderAccountIn(BaseModel):
    provider: str
    label: str
    base_url: str = ""
    api_key: str = ""
    default_model: str = ""
    models: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)


class ProviderAccountUpdateIn(BaseModel):
    label: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    default_model: str | None = None
    models: list[str] | None = None
    env: dict[str, str] | None = None


class SideQuestionIn(BaseModel):
    question: str
    earlier: list[dict[str, Any]] = Field(default_factory=list)


class GroupCreateIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    kind: str = "team"
    name: str
    purpose: str = ""
    lead_agent_id: str = ""
    members: list[str] = Field(default_factory=list)


class GroupUpdateIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    name: str | None = None
    purpose: str | None = None
    lead_agent_id: str | None = None
    memory: dict[str, Any] | None = None
    status: str | None = None


class GroupMessageIn(BaseModel):
    text: str
    author_kind: str = "user"
    author_id: str = "user"
    task_id: str = ""
    reply_to: str = ""
    operation_id: str = ""
    agent_id: str = ""
    request_id: str = ""


class GroupRouteIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    agent_id: str = ""
    task_id: str = ""
    reply_to: str = ""
    text: str = ""


class GroupMemberIn(BaseModel):
    agent_id: str
    role: str = "member"


class GroupTaskIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    title: str
    brief: str = ""
    agent_id: str = ""
    goal_id: str = ""
    priority: int = 0
    origin: str = "channel"
    metadata: dict[str, Any] = Field(default_factory=dict)
    reply_to: str = ""
    task_id: str = ""
    operation_id: str = ""
    expected_revision: int | None = None


class AssignTaskIn(BaseModel):
    agent_id: str
    expected_revision: int | None = None


class GroupReadIn(BaseModel):
    member_id: str
    last_message_id: str = ""


class HandoffIn(BaseModel):
    agent_id: str
    group_id: str = ""
    brief: str = ""
    title: str = ""
    status: str = "backlog"


class MemoryCreateIn(BaseModel):
    content: str
    scope: str = "agent"
    type: str = "fact"
    confidence: float = 0.9
    status: str = "confirmed"


class MemoryUpdateIn(BaseModel):
    content: str | None = None
    scope: str | None = None
    type: str | None = None
    status: str | None = None
    confidence: float | None = None


def dump(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(exclude_none=True, exclude_unset=True)
