"""Expose the legacy ``TOOL_REGISTRY`` through the typed :class:`Tool` contract.

Agent OS v2 used to resolve its tool packs against the typed registry only,
while most capabilities (browser, desktop, office, git, data, media, memory,
tasks, routines) live in the legacy registry.  The result was an agent that
looked ready but had almost no tools.

This adapter keeps one execution path: it calls the legacy ``call_tool``
entrypoint, which already applies argument coercion, sandboxing, timeouts,
audit and MCP/user-tool merging.  It never duplicates a tool implementation.
"""

from __future__ import annotations

import asyncio
from typing import Any

from palimind.agents.tools.base import Tool, ToolResult

#: Tool names that already exist in the typed registry; the typed version wins
#: because it carries an explicit manifest and permissions.
_SKIP: frozenset[str] = frozenset()

_FS_WRITE_HINTS = (
    "write",
    "edit",
    "patch",
    "append",
    "replace",
    "move",
    "copy",
    "mkdir",
    "delete",
    "remove",
    "save",
    "create",
)
_FS_READ_HINTS = ("read", "list", "glob", "grep", "stat", "find", "search")
_SHELL_HINTS = ("shell", "python", "exec", "terminal", "command")
_NETWORK_HINTS = (
    "web",
    "fetch",
    "http",
    "browse",
    "arxiv",
    "rss",
    "mqtt",
    "github",
    "search",
)
_DESKTOP_HINTS = ("desktop", "browser")


def infer_permissions(name: str, meta: dict[str, Any] | None = None) -> tuple[str, ...]:
    """Best-effort permission tags for a legacy tool.

    Legacy entries predate the typed permission model.  The hints below are
    deliberately conservative: a wrong additional tag can only raise an
    approval request, never silently grant a capability.
    """
    lowered = str(name or "").lower()
    perms: set[str] = set()
    if any(hint in lowered for hint in _FS_WRITE_HINTS):
        perms.add("fs-write")
    if any(hint in lowered for hint in _FS_READ_HINTS):
        perms.add("fs-read")
    if any(hint in lowered for hint in _SHELL_HINTS):
        perms.add("shell")
    if any(hint in lowered for hint in _NETWORK_HINTS):
        perms.add("network")
    if any(hint in lowered for hint in _DESKTOP_HINTS):
        perms.add("network")
        if any(hint in lowered for hint in ("click", "type", "key", "input", "control", "fill")):
            perms.add("input")
        else:
            perms.add("screen")
    if "memory" in lowered or "secret" in lowered:
        perms.add("secrets")
    return tuple(sorted(perms))


class LegacyRegistryTool(Tool):
    """A typed façade over one legacy tool entry."""

    def __init__(self, name: str, entry: dict[str, Any]) -> None:
        meta = dict(entry.get("meta") or {})
        self.name = name
        self.description = str(entry.get("description") or "")
        self.parameters = dict(entry.get("parameters") or {})
        self.permissions = infer_permissions(name, meta)
        self.tier = int(meta.get("tier", 3) or 3)
        self.requires_approval = bool(meta.get("requires_approval", True))
        self.timeout_s = int(entry.get("timeout_s", 60) or 60)
        self.parallel_safe = bool(entry.get("parallel_safe", False))
        self.idempotent = bool(entry.get("idempotent", False))
        self.source = "legacy"

    async def run(self, ctx: Any, **kwargs: Any) -> ToolResult:
        # Import lazily: the legacy module imports this package's registry for
        # user tools, so a module-level import would cycle.
        from palimind.llm.mixture_of_expert.tools import call_tool

        try:
            output = await asyncio.to_thread(call_tool, self.name, **kwargs)
        except Exception as exc:  # noqa: BLE001 - tools must never crash a run
            return ToolResult(ok=False, output="", error=str(exc))
        text = str(output)
        ok = not text.startswith(("Error", "Access denied", "Tool '"))
        return ToolResult(ok=ok, output=text, error=None if ok else text)


def legacy_tools(existing: dict[str, Any] | None = None) -> dict[str, LegacyRegistryTool]:
    """Return typed adapters for every loadable legacy tool.

    ``existing`` names are skipped so a manifest-backed tool always wins.
    """
    existing = existing or {}
    try:
        from palimind.llm.mixture_of_expert import tools as legacy

        # Merges folder tools, MCP servers and drop-in user tools.  Best-effort:
        # one unloadable plugin must not hide the rest.
        legacy._register_plugin_tools()
        registry = dict(legacy.TOOL_REGISTRY)
    except Exception:
        return {}
    out: dict[str, LegacyRegistryTool] = {}
    for name, entry in registry.items():
        if name in existing or name in _SKIP or not isinstance(entry, dict):
            continue
        if not callable(entry.get("fn")):
            continue
        try:
            out[name] = LegacyRegistryTool(name, entry)
        except Exception:
            continue
    return out


def merged_registry(typed: dict[str, Any]) -> dict[str, Any]:
    """Merge typed tools with legacy adapters (typed names keep priority)."""
    merged = dict(typed)
    for name, tool in legacy_tools(typed).items():
        merged.setdefault(name, tool)
    return merged
