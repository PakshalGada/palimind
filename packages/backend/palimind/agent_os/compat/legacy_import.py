"""Read the legacy agent definitions into the v2 model.

This is the Week 1 read-only import path.  It never mutates the legacy JSON
files and never deletes anything.  The full chat/run/work migration lands in
Week 8; until then a dry run is the safe default.
"""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain.models import AgentStatus
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.store import agents as agent_store


def _mapping(definition: Any) -> dict[str, Any]:
    display_name = (
        str(getattr(definition, "display_name", "") or "")
        or str(getattr(definition, "title", "") or "")
        or str(getattr(definition, "name", "") or "")
    )
    role = str(getattr(definition, "title", "") or "").strip()
    description = str(getattr(definition, "description", "") or "").strip()
    instructions = str(
        getattr(definition, "custom_instructions", "")
        or getattr(definition, "system_prompt", "")
        or ""
    ).strip()
    pack = str(getattr(definition, "tool_pack", "") or "auto").strip() or "auto"
    provider = str(getattr(definition, "provider", "") or "ollama").strip() or "ollama"
    status = AgentStatus.DISABLED if not bool(getattr(definition, "enabled", True)) else AgentStatus.IDLE
    return {
        "name": str(getattr(definition, "name", "") or ""),
        "display_name": display_name,
        "role": role,
        "description": description,
        "charter": {
            "instructions": instructions,
            "personality": str(getattr(definition, "personality_style", "") or ""),
            "success_criteria": str(getattr(definition, "success_criteria", "") or ""),
        },
        "model": {
            "provider": provider,
            "model": str(getattr(definition, "model", "") or ""),
            "effort": str(getattr(definition, "reasoning_effort", "") or "auto"),
        },
        "capabilities": {
            "tool_packs": [pack],
            "tools": list(getattr(definition, "tools", []) or []),
            "skills": list(getattr(definition, "skills", []) or []),
            "mcp_servers": [],
            "knowledge_scope": dict(getattr(definition, "knowledge_scope", {}) or {}),
            "desk_profile": str(getattr(definition, "browser_profile", "") or "shared"),
        },
        "policy": {
            "autonomy": str(getattr(definition, "autonomy_level", "") or "ask"),
            "rules": [],
            "budgets": {},
            "quiet_hours": {},
            "max_concurrent": int(getattr(definition, "max_concurrent_runs", 1) or 1),
        },
        "workspace": {
            "dir": str(getattr(definition, "workspace_dir", "") or ""),
            "project_id": "",
        },
        "status": status.value,
        "archived_at": str(getattr(definition, "hidden_at", "") or "") or None,
        "memory_scope": str(getattr(definition, "memory_mode", "") or "agent"),
    }


def legacy_agents() -> list[Any]:
    try:
        from palimind.agents.registry import get_registry

        return list(get_registry().all())
    except Exception:  # noqa: BLE001 - absence of legacy data is normal
        return []


def import_legacy(*, dry_run: bool = True, update_existing: bool = False) -> dict[str, Any]:
    definitions = legacy_agents()
    report: list[dict[str, Any]] = []
    imported = 0
    updated = 0
    skipped = 0
    for definition in definitions:
        payload = _mapping(definition)
        name = str(payload.get("name") or "").strip()
        if not name:
            skipped += 1
            report.append({"name": "", "action": "skipped", "reason": "missing name"})
            continue
        existing = agent_store.get_agent_by_name(name)
        if existing is not None:
            if update_existing:
                if not dry_run:
                    agent_service.update_agent(existing.id, payload)
                updated += 1
                report.append({"name": name, "action": "updated", "id": existing.id})
            else:
                skipped += 1
                report.append({"name": name, "action": "skipped", "reason": "already imported"})
            continue
        if dry_run:
            imported += 1
            report.append({"name": name, "action": "would_create", "payload": payload})
            continue
        created = agent_service.create_agent(payload)
        if payload.get("archived_at"):
            created.archived_at = payload["archived_at"]
            agent_store.update_agent(created)
        imported += 1
        report.append({"name": name, "action": "created", "id": created.id})
    return {
        "dry_run": bool(dry_run),
        "legacy_count": len(definitions),
        "imported": imported,
        "updated": updated,
        "skipped": skipped,
        "agents": report,
    }


__all__ = ["import_legacy", "legacy_agents"]
