"""Config-driven expert definitions for the MoE v2 pipeline.

Adding an expert is a config change: edit ``config/experts.json`` (bundled
defaults) or drop an override at ``<workspace>/.palimind/moe_experts.json``.
Each expert points at a specialty prompt file under ``prompts/``.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from palimind.llm.mixture_of_expert.prompt_store import PROMPTS_DIR, load_prompt

CONFIG_DIR = Path(__file__).resolve().parent / "config"
BUNDLED_REGISTRY = CONFIG_DIR / "experts.json"
WORKSPACE_OVERRIDE = Path(".palimind") / "moe_experts.json"

_VALID_TOOL_NAMES: set[str] | None = None


def _valid_tool_names() -> set[str]:
    global _VALID_TOOL_NAMES
    if _VALID_TOOL_NAMES is None:
        from palimind.llm.mixture_of_expert.tools import get_tool_names

        _VALID_TOOL_NAMES = set(get_tool_names())
    return _VALID_TOOL_NAMES


@dataclass(frozen=True)
class ExpertDefinition:
    id: str
    name: str
    specialty: str
    model: str = ""
    temperature: float = 0.4
    tools: tuple[str, ...] = ()
    timeout: float | None = None
    enabled: bool = True

    def as_router_entry(self) -> dict[str, Any]:
        """Compact description exposed to the router (no prompt text)."""
        return {
            "id": self.id,
            "name": self.name,
            "description": self.specialty.split("\n", 1)[0].strip()[:240],
        }


@dataclass
class ExpertRegistry:
    version: int = 1
    path: Path | None = None
    experts: dict[str, ExpertDefinition] = field(default_factory=dict)

    def get(self, expert_id: str) -> ExpertDefinition | None:
        return self.experts.get(expert_id)

    def enabled(self) -> list[ExpertDefinition]:
        return [expert for expert in self.experts.values() if expert.enabled]

    def __iter__(self) -> Iterable[ExpertDefinition]:
        return iter(self.experts.values())

    def router_entries(self) -> list[dict[str, Any]]:
        return [expert.as_router_entry() for expert in self.enabled()]

    def default_expert(self) -> ExpertDefinition:
        for candidate in ("generalist", "reasoner", "communicator"):
            expert = self.experts.get(candidate)
            if expert and expert.enabled:
                return expert
        enabled = self.enabled()
        if enabled:
            return enabled[0]
        raise ValueError("MoE expert registry has no enabled experts")


def _coerce_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _coerce_timeout(value: Any) -> float | None:
    if value in (None, "", 0, "0"):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _parse_expert(entry: dict[str, Any], *, source: Path) -> ExpertDefinition | None:
    expert_id = str(entry.get("id") or "").strip()
    name = str(entry.get("name") or expert_id).strip()
    if not expert_id or not name:
        return None
    specialty_file = str(entry.get("specialty_file") or "").strip()
    specialty = str(entry.get("specialty") or "").strip()
    if specialty_file:
        try:
            specialty = load_prompt(specialty_file).strip()
        except (OSError, ValueError):
            specialty = specialty or ""
    if not specialty:
        specialty = "Answer the user's question accurately and state your uncertainty."

    raw_tools = entry.get("tools") or []
    if not isinstance(raw_tools, list):
        raw_tools = [raw_tools]
    valid = _valid_tool_names()
    tools = tuple(str(tool) for tool in raw_tools if str(tool) in valid)
    temperature = min(2.0, max(0.0, _coerce_float(entry.get("temperature"), 0.4)))
    return ExpertDefinition(
        id=expert_id,
        name=name,
        specialty=specialty,
        model=str(entry.get("model") or "").strip(),
        temperature=temperature,
        tools=tools,
        timeout=_coerce_timeout(entry.get("timeout")),
        enabled=bool(entry.get("enabled", True)),
    )


def _read_registry(path: Path) -> tuple[int, list[dict[str, Any]]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"invalid expert registry at {path}")
    entries = data.get("experts")
    if not isinstance(entries, list):
        raise ValueError(f"expert registry at {path} has no experts list")
    return int(data.get("version") or 1), [e for e in entries if isinstance(e, dict)]


def _merge_entries(
    base: list[dict[str, Any]], override: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for entry in [*base, *override]:
        expert_id = str(entry.get("id") or "").strip()
        if not expert_id:
            continue
        if expert_id not in merged:
            order.append(expert_id)
            merged[expert_id] = dict(entry)
        else:
            merged[expert_id] = {**merged[expert_id], **entry}
    return [merged[expert_id] for expert_id in order]


def load_expert_registry(root: Path | None = None) -> ExpertRegistry:
    """Load the bundled registry, merging a workspace override when present."""
    version, entries = _read_registry(BUNDLED_REGISTRY)
    path = BUNDLED_REGISTRY
    if root is not None:
        override_path = Path(root) / WORKSPACE_OVERRIDE
        if override_path.exists():
            try:
                override_version, override_entries = _read_registry(override_path)
                entries = _merge_entries(entries, override_entries)
                version = max(version, override_version)
                path = override_path
            except (OSError, ValueError, json.JSONDecodeError):
                # A broken user override must not take MoE offline.
                pass

    experts: dict[str, ExpertDefinition] = {}
    for entry in entries:
        expert = _parse_expert(entry, source=path)
        if expert is not None:
            experts[expert.id] = expert
    if not experts:
        raise ValueError("MoE expert registry is empty")
    return ExpertRegistry(version=version, path=path, experts=experts)


def registry_dir() -> Path:
    return PROMPTS_DIR
