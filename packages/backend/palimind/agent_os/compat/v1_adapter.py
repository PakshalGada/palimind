"""Compatibility helpers for the v1 -> v2 cutover.

The legacy ``/api/agents`` routers stay mounted for one release.  This module
exposes the flag state, a small v1-shaped view of a v2 agent and the migration
status so old clients and the UI can report where they are.
"""

from __future__ import annotations

import os
from typing import Any

from palimind.agent_os.domain.models import Agent
from palimind.agent_os.store import imports as import_store


def v2_enabled() -> bool:
    return os.environ.get("PALIMIND_AGENTS_V2", "1").strip().lower() not in (
        "0",
        "false",
        "off",
    )


def v1_enabled() -> bool:
    return os.environ.get("PALIMIND_AGENTS_V1", "1").strip().lower() not in (
        "0",
        "false",
        "off",
    )


def flag_state() -> dict[str, Any]:
    return {
        "v2": v2_enabled(),
        "v1": v1_enabled(),
        "frontend_flag": "VITE_PALIMIND_AGENTS_V2",
        "legacy_routes": "/api/agents" if v1_enabled() else "",
        "new_routes": "/api/v2",
    }


def legacy_agent_payload(agent: Agent) -> dict[str, Any]:
    """A v1-shaped agent record for older clients during cutover."""
    return {
        "id": agent.id,
        "name": agent.name,
        "display_name": agent.display_name or agent.name,
        "title": agent.role,
        "description": agent.description,
        "system_prompt": agent.charter.instructions,
        "model": agent.model.model,
        "provider": agent.model.provider,
        "enabled": agent.status.value != "disabled" and not agent.archived_at,
        "hidden_at": agent.archived_at or "",
        "tool_pack": (agent.capabilities.tool_packs or ["auto"])[0],
        "tools": list(agent.capabilities.tools),
        "skills": list(agent.capabilities.skills),
        "autonomy_level": agent.policy.autonomy,
        "memory_mode": agent.memory_scope,
        "browser_profile": agent.capabilities.desk_profile,
        "workspace_dir": agent.workspace.dir,
        "created_at": agent.created_at,
    }


def migration_status() -> dict[str, Any]:
    return {
        "markers": import_store.count_imported(),
        "by_source": {
            source: import_store.count_imported(source)
            for source in (
                "agent",
                "chat",
                "run",
                "goal",
                "task",
                "queue",
                "team",
                "channel",
                "routine",
                "memory",
            )
        },
        "flags": flag_state(),
    }


__all__ = [
    "flag_state",
    "legacy_agent_payload",
    "migration_status",
    "v1_enabled",
    "v2_enabled",
]
