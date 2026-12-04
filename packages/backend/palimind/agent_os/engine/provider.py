"""Provider boundary for the Agent OS engine.

The wire protocol is the same normalized protocol already used by the legacy
agent runtime (``palimind.agents.providers``).  Agent OS keeps its own factory
registry so v2 can install fakes and future adapters without changing global
state, and falls back to the legacy registry for providers it does not own
(Claude, Codex, ACP, OpenAI-compatible).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from palimind.agents.providers.base import (
    ProviderCapabilities,
    ProviderClient,
    ProviderError,
    ProviderEvent,
    ProviderModel,
)

logger = logging.getLogger(__name__)

ProviderFactory = Callable[[], ProviderClient]

_factories: dict[str, ProviderFactory] = {}


def _defaults() -> None:
    if _factories:
        return
    from palimind.agent_os.engine.providers.fake import ScriptedProvider
    from palimind.agent_os.engine.providers.ollama import OllamaProvider
    from palimind.agent_os.engine.providers.opencode import OpenCodeProvider

    _factories["fake"] = ScriptedProvider
    _factories["ollama"] = OllamaProvider
    _factories["opencode"] = OpenCodeProvider


def register_provider(provider_id: str, factory: ProviderFactory, *, replace: bool = False) -> None:
    _defaults()
    key = str(provider_id or "").strip()
    if not key:
        raise ValueError("provider id is required")
    if key in _factories and not replace:
        raise ValueError(f"provider already registered: {key}")
    _factories[key] = factory


def unregister_provider(provider_id: str) -> None:
    _factories.pop(str(provider_id or ""), None)


def get_provider(provider_id: str) -> ProviderClient | None:
    _defaults()
    key = str(provider_id or "").strip()
    if not key:
        return None
    from palimind.agents.providers import accounts

    account = accounts.current_account()
    factory = _factories.get(key)
    if factory is not None:
        try:
            client = factory()
            client.id = key
            return accounts.configure_client(client, account)
        except Exception as exc:  # noqa: BLE001 - one adapter must not break the API
            logger.warning("Agent OS provider %s failed to initialize: %s", key, exc)
            return None
    try:
        from palimind.agents.providers.registry import get_provider_registry

        registry = get_provider_registry()
        client = registry.create(key) if account else registry.get(key)
        return accounts.configure_client(client, account)
    except Exception:  # noqa: BLE001
        return None


def provider_ids() -> list[str]:
    _defaults()
    ids = set(_factories)
    try:
        from palimind.agents.providers.registry import get_provider_registry

        ids.update(get_provider_registry().ids())
    except Exception:  # noqa: BLE001
        pass
    return sorted(ids)


def provider_status() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for provider_id in provider_ids():
        client = get_provider(provider_id)
        if client is None:
            out.append({"id": provider_id, "available": False, "error": "not available"})
            continue
        out.append(
            {
                "id": provider_id,
                "available": True,
                "capabilities": client.capabilities.as_dict(),
                "error": "",
            }
        )
    return out


def reset_for_tests() -> None:
    _factories.clear()


__all__ = [
    "ProviderCapabilities",
    "ProviderClient",
    "ProviderError",
    "ProviderEvent",
    "ProviderFactory",
    "ProviderModel",
    "get_provider",
    "provider_ids",
    "provider_status",
    "register_provider",
    "reset_for_tests",
    "unregister_provider",
]
