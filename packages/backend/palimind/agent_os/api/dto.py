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


class ReviewAnswerIn(BaseModel):
    answer: str


def dump(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(exclude_none=True, exclude_unset=True)
