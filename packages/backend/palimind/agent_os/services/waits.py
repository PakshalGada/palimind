"""Agent waits for Agent OS v2.

A wait is how an agent ends a turn without polling: a routine or manual run
wakes it, and the next task can read the note.  At most 20 waits stay open per
agent, matching OpenBot's limit.
"""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain.errors import ValidationError
from palimind.agent_os.store import waits as wait_store

MAX_OPEN_WAITS = 20


def open_wait(agent_id: str, note: str, *, routine_id: str = "") -> dict[str, Any]:
    if wait_store.open_count(agent_id) >= MAX_OPEN_WAITS:
        raise ValidationError(
            f"At most {MAX_OPEN_WAITS} waits can be open; close a finished wait first."
        )
    return wait_store.create_wait(agent_id, note, routine_id=routine_id)


def list_waits(agent_id: str, *, status: str = "") -> list[dict[str, Any]]:
    return wait_store.list_waits(agent_id, status=status)


def close_wait(agent_id: str, wait_id: str) -> dict[str, Any]:
    wait = wait_store.get_wait(wait_id)
    if wait is None:
        raise ValidationError("Wait not found")
    if str(wait.get("agent_id")) != str(agent_id):
        raise ValidationError("That wait belongs to another agent")
    updated = wait_store.close_wait(wait_id)
    return updated or wait


def wake(agent_id: str, *, routine_id: str = "") -> list[dict[str, Any]]:
    return wait_store.wake_waits(agent_id, routine_id=routine_id)


__all__ = ["MAX_OPEN_WAITS", "close_wait", "list_waits", "open_wait", "wake"]
