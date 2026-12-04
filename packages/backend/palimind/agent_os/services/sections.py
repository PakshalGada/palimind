"""Sidebar sections for Agent OS v2."""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain.errors import NotFoundError
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import sections as section_store


def list_sections() -> list[dict[str, Any]]:
    return section_store.list_sections()


def create_section(name: str, *, sort_order: int = 0) -> dict[str, Any]:
    return section_store.create_section(name, sort_order=sort_order)


def rename_section(section_id: str, name: str) -> dict[str, Any]:
    return section_store.rename_section(section_id, name)


def delete_section(section_id: str) -> dict[str, Any]:
    # Unassign agents before deleting so a stale id does not survive.
    for agent in agent_store.list_agents(include_archived=True, include_hidden=True):
        if agent.section_id == section_id:
            agent.section_id = ""
            agent_store.update_agent(agent)
    return section_store.delete_section(section_id)


def assign_agent(agent_id: str, section_id: str) -> dict[str, Any]:
    agent = agent_service.get_agent(agent_id)
    section = str(section_id or "").strip()
    if section and section_store.get_section(section) is None:
        raise NotFoundError(f"Section not found: {section}")
    agent.section_id = section
    agent_store.update_agent(agent)
    return agent_service.agent_summary(agent)


__all__ = [
    "assign_agent",
    "create_section",
    "delete_section",
    "list_sections",
    "rename_section",
]
