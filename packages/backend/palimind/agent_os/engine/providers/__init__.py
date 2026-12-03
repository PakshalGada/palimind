"""Provider adapters owned by Agent OS."""

from __future__ import annotations

__all__ = ["OllamaProvider", "OpenCodeProvider", "ScriptedProvider"]


def __getattr__(name: str):
    if name == "OllamaProvider":
        from palimind.agent_os.engine.providers.ollama import OllamaProvider

        return OllamaProvider
    if name == "OpenCodeProvider":
        from palimind.agent_os.engine.providers.opencode import OpenCodeProvider

        return OpenCodeProvider
    if name == "ScriptedProvider":
        from palimind.agent_os.engine.providers.fake import ScriptedProvider

        return ScriptedProvider
    raise AttributeError(name)
