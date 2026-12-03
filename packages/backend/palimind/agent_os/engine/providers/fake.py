"""Deterministic providers for contract tests.

``ScriptedProvider`` yields one scripted list of events per turn, so a test can
describe a multi-step run (message -> tool call -> answer) without a network.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from palimind.agents.providers.base import (
    ProviderCapabilities,
    ProviderEvent,
    ProviderModel,
)


class ScriptedProvider:
    id = "fake"
    capabilities = ProviderCapabilities(
        tools=True,
        vision=False,
        reasoning=True,
        streaming=True,
        usage=True,
        accounts=False,
        attachments=True,
        concurrent_turns=True,
        steering=True,
        context_window=8192,
    )

    def __init__(
        self,
        turns: list[list[ProviderEvent | dict[str, Any]]] | None = None,
        *,
        events: list[ProviderEvent | dict[str, Any]] | None = None,
        model: str = "fake-large",
    ) -> None:
        if turns is None:
            turns = [list(events or [])]
        self.turns = turns
        self.model = model
        self.calls: list[list[dict[str, Any]]] = []
        self.interrupted: list[str] = []
        self.closed = False
        self.sessions: set[str] = set()
        self._turn_index = 0

    async def list_models(self) -> list[ProviderModel]:
        return [
            ProviderModel(
                id=self.model,
                provider=self.id,
                name="Fake Large",
                capabilities=self.capabilities,
                effort_levels=("minimal", "standard", "high"),
                default_effort="standard",
            )
        ]

    async def start_session(
        self,
        thread_id: str,
        *,
        model: str = "",
        system_prompt: str = "",
        tools: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        session_id = f"fake:{thread_id}"
        self.sessions.add(session_id)
        return session_id

    async def resume_session(
        self,
        thread_id: str,
        session_id: str,
        *,
        model: str = "",
        system_prompt: str = "",
        tools: list[dict[str, Any]] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> str:
        self.sessions.add(session_id)
        return session_id

    def _event(self, item: ProviderEvent | dict[str, Any]) -> ProviderEvent:
        if isinstance(item, ProviderEvent):
            return item
        return ProviderEvent(str(item.get("type") or "message"), dict(item.get("payload") or {}))

    async def send_turn(
        self,
        session_id: str,
        messages: list[dict[str, Any]],
        *,
        model: str = "",
        effort: str = "",
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[ProviderEvent]:
        self.calls.append([dict(message) for message in messages])
        index = self._turn_index
        self._turn_index += 1
        scripted = self.turns[index] if index < len(self.turns) else []
        yield ProviderEvent("turn_started", {"session_id": session_id})
        for raw in scripted:
            yield self._event(raw)
        if not scripted:
            yield ProviderEvent("message", {"text": "fake answer"})
        yield ProviderEvent("turn_completed", {"session_id": session_id})

    async def interrupt(self, session_id: str) -> None:
        self.interrupted.append(session_id)

    async def read_usage(self, session_id: str) -> dict[str, Any]:
        return {"prompt_tokens": 1, "completion_tokens": 1}

    async def close(self) -> None:
        self.closed = True


# The old provider tests and API readiness probes use the name FakeProvider.
FakeProvider = ScriptedProvider

__all__ = ["FakeProvider", "ScriptedProvider"]
