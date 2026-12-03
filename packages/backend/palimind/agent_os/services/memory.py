"""Memory editor, learned-item queue and consolidation."""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain.models import MemoryScope, MemoryType
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.store import memory as memory_store


def _publish(agent_id: str) -> None:
    try:
        ev.publish_sync(ev.WORK_CHANGED, {"scope": "memory", "agent_id": agent_id})
    except Exception:  # noqa: BLE001
        pass


def list_memory(
    agent_id: str,
    *,
    status: str = "",
    scope: str = "",
    type: str = "",
    limit: int = 100,
) -> list[dict[str, Any]]:
    agent_service.get_agent(agent_id)
    return [
        item.to_dict()
        for item in memory_store.list_memory(
            agent_id, status=status, scope=scope, type=type, limit=limit
        )
    ]


def learning_queue(agent_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    return list_memory(agent_id, status="pending", limit=limit)


def create_memory(agent_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    agent_service.get_agent(agent_id)
    content = str(payload.get("content") or "").strip()
    if not content:
        raise ValueError("Memory content is required")
    item = memory_store.create_memory(
        agent_id,
        content,
        scope=str(payload.get("scope") or MemoryScope.AGENT.value),
        type=str(payload.get("type") or MemoryType.FACT.value),
        source=str(payload.get("source") or "user"),
        confidence=float(payload.get("confidence") or 0.9),
        status=str(payload.get("status") or "confirmed"),
    )
    _publish(agent_id)
    return item.to_dict()


def update_memory(memory_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    item = memory_store.require_memory(memory_id)
    updated = memory_store.update_memory(
        memory_id,
        content=payload.get("content"),
        scope=payload.get("scope"),
        type=payload.get("type"),
        status=payload.get("status"),
        confidence=payload.get("confidence"),
    )
    _publish(item.agent_id)
    return updated.to_dict()


def delete_memory(memory_id: str) -> dict[str, Any]:
    item = memory_store.require_memory(memory_id)
    deleted = memory_store.delete_memory(memory_id)
    _publish(item.agent_id)
    return {"deleted": deleted, "memory_id": memory_id}


def confirm_memory(memory_id: str) -> dict[str, Any]:
    item = memory_store.require_memory(memory_id)
    updated = memory_store.update_memory(memory_id, status="confirmed")
    _publish(item.agent_id)
    return updated.to_dict()


def dismiss_memory(memory_id: str) -> dict[str, Any]:
    item = memory_store.require_memory(memory_id)
    deleted = memory_store.delete_memory(memory_id)
    _publish(item.agent_id)
    return {"dismissed": deleted, "memory_id": memory_id}


def consolidate(agent_id: str) -> dict[str, Any]:
    result = memory_store.consolidate(agent_id)
    _publish(agent_id)
    return result


def reset_for_tests() -> None:
    return None


__all__ = [
    "confirm_memory",
    "consolidate",
    "create_memory",
    "delete_memory",
    "dismiss_memory",
    "learning_queue",
    "list_memory",
    "update_memory",
]
