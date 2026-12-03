"""Coarse agent-state events for the global SSE feed.

Roster, HQ, Inbox and task views used to poll on independent intervals. This
helper publishes one low-volume event after meaningful mutations; clients
debounce a refresh instead of polling every few seconds.
"""

from __future__ import annotations

from typing import Any


async def publish_agents_changed(kind: str, **data: Any) -> None:
    from palimind.events import hub

    try:
        await hub.publish(
            "global",
            {"type": "agents:changed", "kind": str(kind or "changed"), **data},
            persist=True,
        )
    except Exception as exc:  # noqa: BLE001 - a UI hint must not fail the run
        print(f"[agents] could not publish {kind} event: {exc}")
