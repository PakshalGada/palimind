from __future__ import annotations

import json
import re
import secrets
import threading
import uuid
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

GLOBAL_AGENTS_DIR = Path.home() / ".palimind" / "agents"

TIER_POLICIES = ("tier1", "tier1+2", "all")
RUN_MODES = ("on_demand", "scheduled", "watcher", "webhook")
AUTONOMY_CHOICES = ("off", "supervised", "semi", "high")
MEMORY_MODES = ("off", "private", "shared", "project")
KNOWLEDGE_MODES = ("all", "personal", "project")
# Phase 4.1 / 4.2 / 4.4 configuration.
EFFORT_CHOICES = ("off", "auto", "minimal", "standard", "high", "max")
PLANNING_CHOICES = ("off", "review", "auto")
ORCHESTRATION_CHOICES = ("off", "fan_out", "arena")

SCHEMA_VERSION = 4

_NAME_RE = re.compile(r"^[\w-]{1,64}$")

DEFAULT_MAX_ITERATIONS = 15

# Collaboration and self-description tools belong to the agent contract, not
# to a single tool pack.  They stay visible so delegation works in every pack.
ALWAYS_AVAILABLE_TOOLS: tuple[str, ...] = (
    "tool_search",
    "tool_describe",
    "read_skill",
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

# Named tool bundles. An agent's ``tool_pack`` narrows (and documents) the
# tools it may use; ``auto`` means "all tier-appropriate tools".
TOOL_PACKS: dict[str, list[str]] = {
    "auto": [],
    "research": [
        "web_search",
        "fetch_url",
        "browse_url",
        "browser_open",
        "browser_extract",
        "browser_screenshot",
        "browser_request_takeover",
        "browser_list_profiles",
        "document_search",
        "arxiv_search",
        "semantic_scholar_search",
        "browse_url",
        "summarize",
        "x_search",
        "fetch_rss",
        "knowledge_space",
        "read_file",
        "list_files",
        "glob_files",
        "grep_files",
    ],
    "code": [
        "read_file",
        "list_files",
        "glob_files",
        "grep_files",
        "write_file",
        "search_replace",
        "apply_patch",
        "run_shell",
        "run_python",
        "summarize",
        "git_status",
        "git_diff",
        "git_log",
        "git_show",
        "git_commit",
        "git_branch",
    ],
    "data": [
        "read_file",
        "list_files",
        "glob_files",
        "grep_files",
        "csv_query",
        "sqlite_query",
        "duckdb_query",
        "xlsx_read",
        "xlsx_write",
        "chart_generate",
        "run_python",
        "summarize",
    ],
    "web": [
        "web_search",
        "fetch_url",
        "browse_url",
        "browser_open",
        "browser_extract",
        "browser_screenshot",
        "browser_request_takeover",
        "browser_list_profiles",
        "x_search",
        "fetch_rss",
        "knowledge_space",
        "summarize",
    ],
    "office": [
        "docx_read",
        "docx_write",
        "pptx_read",
        "pptx_write",
        "pdf_merge",
        "pdf_split",
        "pdf_rotate",
        "pdf_read",
        "summarize",
    ],
    "media": [
        "image_generate",
        "image_info",
        "image_ocr",
        "image_caption",
        "audio_transcribe",
        "video_frames",
    ],
    "desktop": [
        "desktop_status",
        "desktop_apps",
        "desktop_snapshot",
        "desktop_find",
        "desktop_wait",
        "desktop_act",
        "desktop_screenshot",
        "desktop_launch",
        "desktop_browser",
    ],
    "custom": [],
}
TOOL_PACK_CHOICES = tuple(TOOL_PACKS)


def resolve_tool_pack(pack: str) -> list[str]:
    """Return the tool ids for *pack* (empty list means unrestricted)."""
    return list(TOOL_PACKS.get(pack or "auto", []))


def resolve_effective_tools(
    definition: Any,
    *,
    extra_tools: Iterable[str] = (),
    skill_tools: Iterable[str] = (),
) -> list[str]:
    """Compose an agent's visible tool allowlist.

    A desktop grant is a capability, not just a permission bit: an agent with
    ``desktop_access``/``desktop_control`` must see the desktop tools even when
    its ``tool_pack`` is ``auto`` or its hand-written tool list predates the
    pack. Otherwise a user can grant Computer Use and the agent still answers
    "desktop_* is not in my tool set".
    """

    pack = str(getattr(definition, "tool_pack", "") or "auto")
    pack_tools = resolve_tool_pack(pack) if pack not in ("auto", "custom") else []
    desktop_granted = bool(
        getattr(definition, "desktop_access", False)
        or getattr(definition, "desktop_control", False)
    )
    desktop_tools = resolve_tool_pack("desktop") if desktop_granted else []
    return list(
        dict.fromkeys(
            [
                *(getattr(definition, "tools", None) or []),
                *pack_tools,
                *desktop_tools,
                *ALWAYS_AVAILABLE_TOOLS,
                *skill_tools,
                *extra_tools,
            ]
        )
    )


def pinned_tools_for(definition: Any, task: str | None = None) -> list[str]:
    """Tools the router must keep visible even in a narrow top-k window.

    Desktop tools are operational capabilities: hiding ``desktop_snapshot`` or
    ``desktop_act`` because the task did not contain the word "desktop" makes
    the grant useless. Keep the minimum observation/action set pinned whenever
    the agent holds a desktop grant and the task looks desktop-related.
    """

    if not (
        getattr(definition, "desktop_access", False)
        or getattr(definition, "desktop_control", False)
    ):
        return []
    if task is not None:
        from palimind.agents.tool_router import is_desktop_task

        if not is_desktop_task(task):
            return []
    return [
        "desktop_status",
        "desktop_apps",
        "desktop_snapshot",
        "desktop_find",
        "desktop_act",
        "desktop_launch",
        "desktop_browser",
    ]


# Risky tools (write/shell/browser mutations) require human approval by
# default. Kept for migration; new agents use ``autonomy_level`` instead.
DEFAULT_HITL_THRESHOLD = 0.5


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _default_knowledge_scope() -> dict[str, Any]:
    return {"mode": "all", "primary_field": "", "extra_fields": []}


@dataclass
class AgentDefinition:
    id: str
    name: str
    created_at: str
    system_prompt: str
    model: str
    temperature: float
    context_budget: int
    tools: list[str]
    tier_policy: str
    run_mode: str
    schedule: str | None
    watcher_pattern: str | None
    max_iterations: int
    write_access: bool
    shell_access: bool
    enabled: bool
    # ── Identity / onboarding ───────────────────────────────────────────
    schema_version: int = SCHEMA_VERSION
    display_name: str = ""
    title: str = ""
    description: str = ""
    avatar_type: str = "bot"
    avatar_upload: str = ""
    avatar_config: dict[str, Any] = field(default_factory=dict)
    goal: str = ""
    custom_instructions: str = ""
    personality_style: str = ""
    # ── Autonomy / memory / scope ───────────────────────────────────────
    autonomy_level: str = "semi"
    memory_mode: str = "private"
    knowledge_scope: dict[str, Any] = field(default_factory=_default_knowledge_scope)
    max_concurrent_runs: int = 1
    # ── Legacy / advanced ───────────────────────────────────────────────
    human_in_loop_threshold: float = DEFAULT_HITL_THRESHOLD
    approval_explicit: bool = False
    self_critique: bool = False
    skills: list[str] = field(default_factory=list)
    webhook_token: str = ""
    reasoning_effort: str = "auto"
    planning_mode: str = "off"
    orchestration: str = "off"
    orchestration_agents: int = 0
    verify_confidence_threshold: float = 0.0
    success_criteria: str = ""
    # ── Teams / workspace / reliability ─────────────────────────────────
    always_allow_tools: list[str] = field(default_factory=list)
    # Per-tool override: "allow" skips approval, "deny" blocks the tool, and
    # "ask" forces the normal approval path (the default when absent).
    tool_policies: dict[str, str] = field(default_factory=dict)
    workspace_dir: str = ""
    team_ids: list[str] = field(default_factory=list)
    tool_pack: str = "auto"
    # Every registered tool is available to the agent; approvals still gate
    # risky actions. New API-created agents default to True; a programmatic
    # AgentDefinition.new() keeps the legacy narrow default unless asked.
    unrestricted_tools: bool = False
    # ── Computer use (Linux) ────────────────────────────────────────────
    desktop_access: bool = False
    desktop_control: bool = False
    desktop_allowed_apps: list[str] = field(default_factory=list)
    # ── Provider, tasks, browser, sections, automation ──────────────────
    provider: str = "ollama"
    provider_account_id: str = ""
    backup_models: list[dict[str, Any]] = field(default_factory=list)
    browser_profile: str = "shared"
    section_id: str = ""
    hidden_at: str = ""
    schedule_routine_id: str = ""
    schedule_migrated_at: str = ""
    task_limit: int = 2
    busy_message_mode: str = "queue"
    allow_automation: bool = False
    notifications: dict[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return self.display_name or self.title or self.name

    # ── construction helpers ────────────────────────────────────────────

    @classmethod
    def new(
        cls,
        name: str,
        *,
        display_name: str = "",
        title: str = "",
        description: str = "",
        system_prompt: str = "",
        model: str = "",
        temperature: float = 0.2,
        context_budget: int = 8000,
        tools: list[str] | None = None,
        tier_policy: str = "all",
        run_mode: str = "on_demand",
        schedule: str | None = None,
        watcher_pattern: str | None = None,
        max_iterations: int = DEFAULT_MAX_ITERATIONS,
        human_in_loop_threshold: float = DEFAULT_HITL_THRESHOLD,
        write_access: bool = True,
        shell_access: bool = True,
        enabled: bool = True,
        self_critique: bool = False,
        skills: list[str] | None = None,
        webhook_token: str = "",
        field_root: Path | None = None,  # kept for callers; scope is resolved at runtime
        reasoning_effort: str = "auto",
        planning_mode: str = "off",
        orchestration: str = "off",
        orchestration_agents: int = 0,
        verify_confidence_threshold: float = 0.0,
        success_criteria: str = "",
        goal: str = "",
        custom_instructions: str = "",
        personality_style: str = "",
        autonomy_level: str = "semi",
        memory_mode: str = "private",
        knowledge_scope: dict[str, Any] | None = None,
        max_concurrent_runs: int = 1,
        avatar_type: str = "bot",
        avatar_upload: str = "",
        avatar_config: dict[str, Any] | None = None,
        always_allow_tools: list[str] | None = None,
        tool_policies: dict[str, str] | None = None,
        workspace_dir: str = "",
        team_ids: list[str] | None = None,
        tool_pack: str = "auto",
        unrestricted_tools: bool = False,
        desktop_access: bool = False,
        desktop_control: bool = False,
        desktop_allowed_apps: list[str] | None = None,
        provider: str = "ollama",
        provider_account_id: str = "",
        backup_models: list[dict[str, Any]] | None = None,
        browser_profile: str = "shared",
        section_id: str = "",
        hidden_at: str = "",
        schedule_routine_id: str = "",
        schedule_migrated_at: str = "",
        task_limit: int = 2,
        busy_message_mode: str = "queue",
        allow_automation: bool = False,
        notifications: dict[str, Any] | None = None,
    ) -> AgentDefinition:
        return cls(
            id=str(uuid.uuid4()),
            name=name,
            created_at=_now_iso(),
            system_prompt=system_prompt,
            model=model,
            temperature=temperature,
            context_budget=context_budget,
            tools=list(tools or []),
            tier_policy=tier_policy,
            run_mode=run_mode,
            schedule=schedule,
            watcher_pattern=watcher_pattern,
            max_iterations=max_iterations,
            human_in_loop_threshold=human_in_loop_threshold,
            write_access=write_access,
            shell_access=shell_access,
            enabled=enabled,
            display_name=display_name or title or name,
            title=title,
            description=description,
            avatar_type=avatar_type,
            avatar_upload=avatar_upload,
            avatar_config=dict(avatar_config or {}),
            goal=goal,
            custom_instructions=custom_instructions,
            personality_style=personality_style,
            autonomy_level=autonomy_level,
            memory_mode=memory_mode,
            knowledge_scope=dict(knowledge_scope or _default_knowledge_scope()),
            max_concurrent_runs=max_concurrent_runs,
            self_critique=self_critique,
            skills=list(skills or []),
            webhook_token=webhook_token or secrets.token_urlsafe(24),
            reasoning_effort=reasoning_effort,
            planning_mode=planning_mode,
            orchestration=orchestration,
            orchestration_agents=orchestration_agents,
            verify_confidence_threshold=verify_confidence_threshold,
            success_criteria=success_criteria,
            always_allow_tools=list(always_allow_tools or []),
            tool_policies=dict(tool_policies or {}),
            workspace_dir=workspace_dir,
            team_ids=list(team_ids or []),
            tool_pack=tool_pack,
            unrestricted_tools=unrestricted_tools,
            desktop_access=desktop_access or desktop_control,
            desktop_control=desktop_control,
            desktop_allowed_apps=list(desktop_allowed_apps or []),
            provider=provider,
            provider_account_id=provider_account_id,
            backup_models=list(backup_models or []),
            browser_profile=browser_profile,
            section_id=section_id,
            hidden_at=hidden_at,
            schedule_routine_id=schedule_routine_id,
            schedule_migrated_at=schedule_migrated_at,
            task_limit=task_limit,
            busy_message_mode=busy_message_mode,
            allow_automation=allow_automation,
            notifications=dict(notifications or {}),
        )

    # ── serialization ───────────────────────────────────────────────────

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AgentDefinition:
        known = {f.name for f in fields(cls)}
        cleaned = {k: v for k, v in data.items() if k in known}

        cleaned.setdefault("id", str(uuid.uuid4()))
        cleaned.setdefault("created_at", _now_iso())
        cleaned.setdefault("system_prompt", "")
        cleaned.setdefault("model", "")
        cleaned.setdefault("temperature", 0.2)
        cleaned.setdefault("context_budget", 8000)
        cleaned.setdefault("tools", [])
        cleaned.setdefault("tier_policy", "tier1+2")
        cleaned.setdefault("run_mode", "on_demand")
        cleaned.setdefault("schedule", None)
        cleaned.setdefault("watcher_pattern", None)
        cleaned.setdefault("max_iterations", DEFAULT_MAX_ITERATIONS)
        cleaned.setdefault("human_in_loop_threshold", DEFAULT_HITL_THRESHOLD)
        cleaned.setdefault("write_access", False)
        cleaned.setdefault("shell_access", False)
        cleaned.setdefault("enabled", True)
        cleaned.setdefault("approval_explicit", False)
        cleaned.setdefault("self_critique", False)
        cleaned.setdefault("skills", [])
        cleaned.setdefault("webhook_token", "")
        cleaned.setdefault("reasoning_effort", "auto")
        cleaned.setdefault("planning_mode", "off")
        cleaned.setdefault("orchestration", "off")
        cleaned.setdefault("orchestration_agents", 0)
        cleaned.setdefault("verify_confidence_threshold", 0.0)
        cleaned.setdefault("success_criteria", "")
        cleaned.setdefault("always_allow_tools", [])
        cleaned.setdefault("tool_policies", {})
        cleaned.setdefault("workspace_dir", "")
        cleaned.setdefault("team_ids", [])
        cleaned.setdefault("tool_pack", "auto")
        cleaned.setdefault("unrestricted_tools", True)
        cleaned.setdefault("desktop_access", False)
        cleaned.setdefault("desktop_control", False)
        cleaned.setdefault("desktop_allowed_apps", [])
        cleaned.setdefault("provider", "ollama")
        cleaned.setdefault("provider_account_id", "")
        cleaned.setdefault("backup_models", [])
        cleaned.setdefault("browser_profile", "shared")
        cleaned.setdefault("section_id", "")
        cleaned.setdefault("hidden_at", "")
        cleaned.setdefault("schedule_routine_id", "")
        cleaned.setdefault("schedule_migrated_at", "")
        cleaned.setdefault("task_limit", 2)
        cleaned.setdefault("busy_message_mode", "queue")
        cleaned.setdefault("allow_automation", False)
        cleaned.setdefault("notifications", {})

        try:
            schema = int(cleaned.get("schema_version") or 1)
        except (TypeError, ValueError):
            schema = 1
        raw_memory_mode = str(data.get("memory_mode") or "")
        raw_scope = str(data.get("memory_scope") or "field")

        # Identity: the display name falls back to title/handle.
        cleaned.setdefault("title", "")
        cleaned.setdefault("description", "")
        if not str(cleaned.get("display_name") or "").strip():
            cleaned["display_name"] = str(cleaned.get("title") or cleaned.get("name") or "")
        cleaned.setdefault("avatar_type", "bot")
        if cleaned.get("avatar_type") not in ("bot", "upload"):
            cleaned["avatar_type"] = "bot"
        cleaned.setdefault("avatar_upload", "")
        avatar_config = cleaned.get("avatar_config")
        cleaned["avatar_config"] = dict(avatar_config) if isinstance(avatar_config, dict) else {}
        cleaned.setdefault("goal", "")
        cleaned.setdefault("custom_instructions", "")
        cleaned.setdefault("personality_style", "")

        # Autonomy: map the legacy threshold onto the new levels.
        if schema < 2 or not cleaned.get("autonomy_level"):
            try:
                threshold = float(cleaned.get("human_in_loop_threshold") or 0.0)
            except (TypeError, ValueError):
                threshold = DEFAULT_HITL_THRESHOLD
            cleaned["autonomy_level"] = "off" if threshold <= 0 else "semi"
        if cleaned.get("autonomy_level") not in AUTONOMY_CHOICES:
            cleaned["autonomy_level"] = "semi"

        # Memory: the old "shared" label meant per-agent global memory.
        if schema < 2 or raw_memory_mode not in MEMORY_MODES:
            cleaned["memory_mode"] = "off" if raw_scope == "none" else "private"
        elif cleaned["memory_mode"] not in MEMORY_MODES:
            cleaned["memory_mode"] = "private"

        # Knowledge scope: default to all known bases.
        scope = cleaned.get("knowledge_scope")
        if not isinstance(scope, dict) or not scope.get("mode"):
            legacy_fields = data.get("context_fields") or []
            scope = {
                "mode": "all",
                "primary_field": "",
                "extra_fields": [str(p) for p in legacy_fields if p],
            }
        mode = scope.get("mode")
        if mode not in KNOWLEDGE_MODES:
            mode = "all"
        cleaned["knowledge_scope"] = {
            "mode": mode,
            "primary_field": str(scope.get("primary_field") or ""),
            "extra_fields": [str(p) for p in (scope.get("extra_fields") or []) if p],
        }
        cleaned.setdefault("max_concurrent_runs", 1)

        for key in ("always_allow_tools", "team_ids", "desktop_allowed_apps"):
            value = cleaned.get(key)
            cleaned[key] = [str(v) for v in value] if isinstance(value, list) else []
        policies = cleaned.get("tool_policies")
        cleaned["tool_policies"] = (
            {
                str(key): str(value)
                for key, value in policies.items()
                if str(value) in ("allow", "ask", "deny")
            }
            if isinstance(policies, dict)
            else {}
        )
        cleaned["desktop_access"] = bool(cleaned.get("desktop_access"))
        # Control implies observation: an agent that may act must first see.
        cleaned["desktop_control"] = bool(cleaned.get("desktop_control"))
        if cleaned["desktop_control"]:
            cleaned["desktop_access"] = True
        cleaned["workspace_dir"] = str(cleaned.get("workspace_dir") or "")
        if cleaned.get("tool_pack") not in TOOL_PACK_CHOICES:
            cleaned["tool_pack"] = "auto"
        cleaned["provider"] = str(cleaned.get("provider") or "ollama")
        cleaned["provider_account_id"] = str(cleaned.get("provider_account_id") or "")
        cleaned["browser_profile"] = str(cleaned.get("browser_profile") or "shared")
        cleaned["section_id"] = str(cleaned.get("section_id") or "")
        cleaned["hidden_at"] = str(cleaned.get("hidden_at") or "")
        cleaned["schedule_routine_id"] = str(cleaned.get("schedule_routine_id") or "")
        cleaned["schedule_migrated_at"] = str(cleaned.get("schedule_migrated_at") or "")
        try:
            cleaned["task_limit"] = max(1, min(int(cleaned.get("task_limit") or 2), 8))
        except (TypeError, ValueError):
            cleaned["task_limit"] = 2
        if cleaned.get("busy_message_mode") not in ("queue", "steer"):
            cleaned["busy_message_mode"] = "queue"
        cleaned["allow_automation"] = bool(cleaned.get("allow_automation"))
        cleaned["unrestricted_tools"] = bool(cleaned.get("unrestricted_tools", True))
        cleaned["notifications"] = (
            cleaned.get("notifications") if isinstance(cleaned.get("notifications"), dict) else {}
        )
        cleaned["backup_models"] = (
            [m for m in (cleaned.get("backup_models") or []) if isinstance(m, dict)]
            if isinstance(cleaned.get("backup_models"), list)
            else []
        )

        cleaned["schema_version"] = SCHEMA_VERSION
        if not cleaned.get("webhook_token"):
            cleaned["webhook_token"] = secrets.token_urlsafe(24)
        return cls(**cleaned)


def validate_definition(defn: AgentDefinition) -> str | None:
    """Return an error string for an invalid definition, else None."""
    if not _NAME_RE.match(defn.name):
        return "name must be 1-64 chars of letters, digits, underscore or dash (no spaces)"
    if len(defn.display_name or "") > 120:
        return "display name must be 120 characters or fewer"
    if defn.tier_policy not in TIER_POLICIES:
        return f"tier_policy must be one of {TIER_POLICIES}"
    if defn.autonomy_level not in AUTONOMY_CHOICES:
        return f"autonomy_level must be one of {AUTONOMY_CHOICES}"
    if not (1 <= int(defn.task_limit or 2) <= 8):
        return "task_limit must be between 1 and 8"
    if defn.busy_message_mode not in ("queue", "steer"):
        return "busy_message_mode must be 'queue' or 'steer'"
    if defn.memory_mode not in MEMORY_MODES:
        return f"memory_mode must be one of {MEMORY_MODES}"
    scope = defn.knowledge_scope or {}
    if scope.get("mode") not in KNOWLEDGE_MODES:
        return f"knowledge_scope.mode must be one of {KNOWLEDGE_MODES}"
    if scope.get("mode") == "project" and not str(scope.get("primary_field") or "").strip():
        return "Project knowledge scope requires a primary knowledge base"
    if defn.run_mode not in RUN_MODES:
        return f"run_mode must be one of {RUN_MODES}"
    if defn.run_mode == "scheduled":
        if not defn.schedule:
            return "run_mode 'scheduled' requires a cron schedule"
        cron_error = validate_cron(defn.schedule)
        if cron_error:
            return cron_error
    if defn.run_mode == "watcher" and not defn.watcher_pattern:
        return "run_mode 'watcher' requires a watcher_pattern glob"
    if not (1 <= int(defn.max_iterations or 0) <= 200):
        return "max_iterations must be between 1 and 200"
    if not (1000 <= int(defn.context_budget or 0) <= 200_000):
        return "context_budget must be between 1000 and 200000"
    try:
        concurrency = int(defn.max_concurrent_runs)
    except (TypeError, ValueError):
        concurrency = 0
    if not (1 <= concurrency <= 16):
        return "max_concurrent_runs must be between 1 and 16"
    if len(defn.avatar_upload or "") > 800_000:
        return "avatar image is too large (max ~512 KB)"
    if not (0.0 <= float(defn.human_in_loop_threshold or 0.0) <= 1.0):
        return "human_in_loop_threshold must be in [0.0, 1.0]"
    if defn.reasoning_effort not in EFFORT_CHOICES:
        return f"reasoning_effort must be one of {EFFORT_CHOICES}"
    if defn.planning_mode not in PLANNING_CHOICES:
        return f"planning_mode must be one of {PLANNING_CHOICES}"
    if defn.orchestration not in ORCHESTRATION_CHOICES:
        return f"orchestration must be one of {ORCHESTRATION_CHOICES}"
    if not (0 <= int(defn.orchestration_agents or 0) <= 8):
        return "orchestration_agents must be between 0 and 8"
    if not (0.0 <= float(defn.verify_confidence_threshold or 0.0) <= 1.0):
        return "verify_confidence_threshold must be in [0.0, 1.0]"
    if defn.tool_pack not in TOOL_PACK_CHOICES:
        return f"tool_pack must be one of {TOOL_PACK_CHOICES}"
    if defn.desktop_control and not defn.desktop_access:
        return "desktop_control requires desktop_access"
    if len(defn.always_allow_tools or []) > 64:
        return "too many always-allow tools"
    if len(defn.tool_policies or {}) > 256:
        return "too many tool policies"
    if any(value not in ("allow", "ask", "deny") for value in (defn.tool_policies or {}).values()):
        return "tool policies must be allow, ask or deny"
    if len(str(defn.workspace_dir or "")) > 512:
        return "workspace_dir is too long"
    return None


def validate_cron(expr: str) -> str | None:
    """Lightweight validation of a 5-field cron expression."""
    fields = expr.split()
    if len(fields) != 5:
        return "schedule must be a 5-field cron expression (minute hour dom month dow)"
    for idx, part in enumerate(fields):
        ranges = {
            0: (0, 59),
            1: (0, 23),
            2: (1, 31),
            3: (1, 12),
            4: (0, 7),
        }
        lo, hi = ranges[idx]
        for atom in part.split(","):
            atom = atom.strip()
            if atom == "*":
                continue
            if "/" in atom:
                base, step = atom.split("/", 1)
                if not step.isdigit():
                    return f"invalid schedule field '{part}'"
                if int(step) == 0:
                    # "*/0" would silently never fire.
                    return f"step must be at least 1 in schedule field '{part}'"
                if base != "*" and not base.isdigit():
                    return f"invalid schedule field '{part}'"
                continue
            if "-" in atom:
                a, b = atom.split("-", 1)
                if not a.isdigit() or not b.isdigit():
                    return f"invalid schedule field '{part}'"
                a_i, b_i = int(a), int(b)
                if a_i < lo or b_i > hi:
                    return f"value out of range in schedule field '{part}'"
                if a_i > b_i:
                    # The matcher has no wrap-around ranges; "5-1" never fires.
                    return f"range start must not exceed end in schedule field '{part}'"
                continue
            if not atom.isdigit():
                return f"invalid schedule field '{part}'"
            val = int(atom)
            if val < lo or val > hi:
                return f"value out of range in schedule field '{part}'"
    return None


class AgentCatalog:
    """Owns all on-disk access to agent definitions.

    Definitions live in two locations:
      - global:   ~/.palimind/agents/{name}.json
      - field:    {field_root}/.palimind/agents/{name}.json

    Both are loaded and merged on load(); on a name collision the
    field-scoped definition wins.
    """

    def __init__(self, field_root: Path | None = None) -> None:
        self.field_root: Path | None = field_root
        self._by_id: dict[str, AgentDefinition] = {}
        self._by_name: dict[str, AgentDefinition] = {}
        self._lock = threading.Lock()

    # ── paths ───────────────────────────────────────────────────────────

    def _dir_for(self, defn: AgentDefinition) -> Path:
        # Agents are global — definitions always live in ~/.palimind/agents.
        return GLOBAL_AGENTS_DIR

    # ── loading / merging ───────────────────────────────────────────────

    def load(self) -> AgentCatalog:

        def _load_dir(path: Path, target: dict[str, tuple[AgentDefinition, int]]):
            if not path.exists():
                return
            for f in sorted(path.glob("*.json")):
                try:
                    data = json.loads(f.read_text("utf-8"))
                    defn = AgentDefinition.from_dict(data)
                    target[defn.name] = (defn, 0)
                except Exception as e:
                    print(f"[agents] skipping invalid definition {f}: {e}")

        target: dict[str, tuple[AgentDefinition, int]] = {}
        _load_dir(GLOBAL_AGENTS_DIR, target)

        with self._lock:
            self._by_name = {name: defn for name, (defn, _p) in target.items()}
            self._by_id = {defn.id: defn for defn in self._by_name.values()}
        return self

    # ── queries ─────────────────────────────────────────────────────────

    def all(self) -> list[AgentDefinition]:
        with self._lock:
            return sorted(self._by_name.values(), key=lambda d: d.name.lower())

    def enabled_agents(self) -> list[AgentDefinition]:
        return [d for d in self.all() if d.enabled]

    def get(self, name: str) -> AgentDefinition | None:
        with self._lock:
            return self._by_name.get(name)

    def get_by_id(self, agent_id: str) -> AgentDefinition | None:
        with self._lock:
            return self._by_id.get(agent_id)

    def get_by_webhook_token(self, token: str) -> AgentDefinition | None:
        if not token:
            return None
        with self._lock:
            for defn in self._by_name.values():
                if defn.webhook_token and secrets.compare_digest(defn.webhook_token, token):
                    return defn
        return None

    # ── mutation ────────────────────────────────────────────────────────

    def create(self, defn: AgentDefinition) -> AgentDefinition:
        error = validate_definition(defn)
        if error:
            raise ValueError(error)
        with self._lock:
            if defn.name in self._by_name:
                raise ValueError(f"An agent named '{defn.name}' already exists")
            self._write(defn)
            self._by_name[defn.name] = defn
            self._by_id[defn.id] = defn
        return defn

    def update(self, agent_id: str, changes: dict[str, Any]) -> AgentDefinition:
        with self._lock:
            existing = self._by_id.get(agent_id)
            if existing is None:
                raise KeyError(f"Agent not found: {agent_id}")
            data = existing.to_dict()
            data.update(changes)
            # id / created_at are immutable
            data["id"] = existing.id
            data["created_at"] = existing.created_at
            # Changing the HITL threshold is an explicit approval decision.
            if "human_in_loop_threshold" in changes:
                data["approval_explicit"] = True
            new_defn = AgentDefinition.from_dict(data)
            error = validate_definition(new_defn)
            if error:
                raise ValueError(error)
            if new_defn.name != existing.name and new_defn.name in self._by_name:
                raise ValueError(f"An agent named '{new_defn.name}' already exists")
            # remove old file if name changed
            old_path = self._dir_for(existing) / f"{existing.name}.json"
            new_path = self._dir_for(new_defn) / f"{new_defn.name}.json"
            self._write(new_defn)
            if old_path != new_path and old_path.exists():
                try:
                    old_path.unlink()
                except OSError:
                    pass
            self._by_name.pop(existing.name, None)
            self._by_name[new_defn.name] = new_defn
            self._by_id[agent_id] = new_defn
            return new_defn

    def delete(self, agent_id: str) -> None:
        with self._lock:
            existing = self._by_id.get(agent_id)
            if existing is None:
                raise KeyError(f"Agent not found: {agent_id}")
            path = self._dir_for(existing) / f"{existing.name}.json"
            if path.exists():
                try:
                    path.unlink()
                except OSError as e:
                    raise OSError(f"Failed to delete agent file {path}: {e}") from e
            self._by_name.pop(existing.name, None)
            self._by_id.pop(agent_id, None)
        try:
            from palimind.agents.lifecycle import purge_agent_data

            purge_agent_data(agent_id)
        except Exception as e:
            print(f"[agents] cleanup failed for {agent_id}: {e}")

    def delete_all(self) -> int:
        """Delete every agent definition and all of its on-disk data."""
        with self._lock:
            ids = list(self._by_id.keys())
        deleted = 0
        for agent_id in ids:
            try:
                self.delete(agent_id)
                deleted += 1
            except Exception:
                continue
        return deleted

    def _write(self, defn: AgentDefinition) -> None:
        path = self._dir_for(defn) / f"{defn.name}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(defn.to_dict(), indent=2), "utf-8")


def migrate_field_agents(field_roots: list[Path]) -> int:
    """Copy any field-scoped agent definitions into the global agents dir.

    Agents are now global; field-scoped definitions are migrated once so the
    user keeps their agents. A same-named global agent is never overwritten
    (the field copy is skipped). Returns the number of migrated agents.
    """
    GLOBAL_AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    migrated = 0
    seen_global = {p.stem for p in GLOBAL_AGENTS_DIR.glob("*.json")}
    for root in field_roots:
        if root is None:
            continue
        field_dir = Path(root) / ".palimind" / "agents"
        if not field_dir.is_dir():
            continue
        for f in sorted(field_dir.glob("*.json")):
            name = f.stem
            if name in seen_global:
                continue
            try:
                data = json.loads(f.read_text("utf-8"))
                defn = AgentDefinition.from_dict(data)
                if defn.name != name:
                    name = defn.name
                if name in seen_global:
                    continue
                defn.schema_version = SCHEMA_VERSION
                target = GLOBAL_AGENTS_DIR / f"{defn.name}.json"
                if target.exists():
                    continue
                target.write_text(json.dumps(defn.to_dict(), indent=2), "utf-8")
                seen_global.add(defn.name)
                migrated += 1
                # Field-scoped definitions no longer exist — remove the source
                # copy so no per-knowledge-base agent files linger.
                try:
                    f.unlink()
                except OSError:
                    pass
            except Exception as e:
                print(f"[agents] failed to migrate field agent {f}: {e}")
    # Drop the now-empty per-field agents directories so nothing reads them.
    for root in field_roots:
        if root is None:
            continue
        field_dir = Path(root) / ".palimind" / "agents"
        try:
            if field_dir.is_dir() and not any(field_dir.iterdir()):
                field_dir.rmdir()
        except OSError:
            pass
    return migrated


def migrate_field_chats(field_roots: list[Path]) -> int:
    """Merge per-knowledge-base agent chats into the single global chat log.

    Chats are now global (one conversation per agent across all KBs). For each
    ``{field}/.palimind/agents/chats/{agent_id}.json`` the entries are merged
    into ``~/.palimind/agents/chats/{agent_id}.json`` — union sorted by
    timestamp, deduplicated on ``(role, content, timestamp)`` — then the field
    copy is deleted. Returns the number of chat files migrated.
    """
    global_chats = Path.home() / ".palimind" / "agents" / "chats"
    global_chats.mkdir(parents=True, exist_ok=True)
    migrated = 0
    for root in field_roots:
        if root is None:
            continue
        chats_dir = Path(root) / ".palimind" / "agents" / "chats"
        if not chats_dir.is_dir():
            continue
        for f in sorted(chats_dir.glob("*.json")):
            agent_id = f.stem
            try:
                entries = json.loads(f.read_text("utf-8"))
                if not isinstance(entries, list):
                    continue
                merged: dict[tuple, dict] = {}
                target = global_chats / f"{agent_id}.json"
                if target.exists():
                    try:
                        for e in json.loads(target.read_text("utf-8")):
                            if isinstance(e, dict):
                                merged[(e.get("role"), e.get("content"), e.get("timestamp"))] = e
                    except Exception:
                        pass
                for e in entries:
                    if isinstance(e, dict):
                        merged[(e.get("role"), e.get("content"), e.get("timestamp"))] = e
                merged_list = sorted(
                    merged.values(), key=lambda e: float(e.get("timestamp", 0) or 0)
                )
                target.write_text(json.dumps(merged_list, indent=2), "utf-8")
                try:
                    f.unlink()
                except OSError:
                    pass
                migrated += 1
            except Exception as e:
                print(f"[agents] failed to migrate field chat {f}: {e}")
        try:
            if not any(chats_dir.iterdir()):
                chats_dir.rmdir()
        except OSError:
            pass
    return migrated
