"""OpenCode adapter.

OpenCode models are served by PaliMind's local OpenCode proxy using the same
Ollama wire format as the native runtime, so the adapter differs from Ollama
only in the base URL and proxy lifecycle.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from palimind.agents.providers.base import (
    ProviderCapabilities,
    ProviderError,
    ProviderEvent,
    ProviderModel,
)


def _proxy_url() -> str:
    from palimind.opencode.router import PROXY_URL

    return PROXY_URL.rstrip("/")


def _ensure_proxy() -> bool:
    try:
        from palimind.opencode.router import ensure_proxy

        return bool(ensure_proxy())
    except Exception:  # noqa: BLE001 - readiness is reported, never raised
        return False


class OpenCodeProvider:
    id = "opencode"
    capabilities = ProviderCapabilities(
        tools=True,
        vision=True,
        reasoning=True,
        streaming=True,
        usage=True,
        accounts=True,
        attachments=True,
        concurrent_turns=True,
        steering=False,
        context_window=0,
    )

    async def list_models(self) -> list[ProviderModel]:
        if not _ensure_proxy():
            return []
        from palimind.opencode.router import fetch_ollama_model_ids

        ids = await asyncio.to_thread(fetch_ollama_model_ids, _proxy_url())
        return [
            ProviderModel(
                id=model_id,
                provider=self.id,
                name=model_id,
                capabilities=self.capabilities,
                metadata={"local_proxy": True},
            )
            for model_id in sorted(ids)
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
        _ensure_proxy()
        return thread_id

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
        _ensure_proxy()
        return session_id or thread_id

    async def send_turn(
        self,
        session_id: str,
        messages: list[dict[str, Any]],
        *,
        model: str = "",
        effort: str = "",
        tools: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[ProviderEvent]:
        from palimind.llm.mixture_of_expert.llm import LLMError, llm_chat

        yield ProviderEvent("turn_started", {"session_id": session_id, "provider": self.id})
        try:
            result = await asyncio.to_thread(
                llm_chat,
                messages,
                model,
                _proxy_url(),
                tools=tools,
            )
        except LLMError as exc:
            cause = "timeout" if "timed out" in str(exc).lower() else "unknown"
            raise ProviderError(str(exc), cause=cause, retryable=bool(exc.transient)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(str(exc), cause="network", retryable=True) from exc

        content = str(result.get("content") or "")
        for call in result.get("tool_calls") or []:
            yield ProviderEvent(
                "tool_call", {"name": call.get("name"), "arguments": call.get("arguments") or {}}
            )
        if content:
            yield ProviderEvent("message", {"text": content})
        usage = result.get("usage") or {}
        if usage:
            yield ProviderEvent("usage", dict(usage))
        yield ProviderEvent("turn_completed", {"session_id": session_id, "text": content})

    async def interrupt(self, session_id: str) -> None:
        return None

    async def read_usage(self, session_id: str) -> dict[str, Any]:
        return {}

    async def close(self) -> None:
        return None


__all__ = ["OpenCodeProvider"]
