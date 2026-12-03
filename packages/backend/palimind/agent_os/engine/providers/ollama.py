"""Ollama adapter.

Ollama is stateless, so the thread id is the resume key.  The adapter is a
thin alias over the proven legacy implementation; the Agent OS engine owns
policy, persistence and tool execution.
"""

from __future__ import annotations

from palimind.agents.providers.ollama import OllamaProvider

__all__ = ["OllamaProvider"]
