"""Sparse, schema-validated routing for the MoE v2 pipeline.

The router chooses a small set of experts instead of running the whole
registry. It validates the model's JSON, retries once with a repair prompt,
then falls back to a deterministic decision. Router health is tracked in
process so selection collapse onto one expert is visible.
"""

from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from palimind.llm.mixture_of_expert.expert_registry import ExpertRegistry
from palimind.llm.mixture_of_expert.llm import llm_chat_safe
from palimind.llm.mixture_of_expert.prompt_store import render_prompt
from palimind.llm.mixture_of_expert.structured import extract_json

COMPLEXITY_LIMITS = {"trivial": 1, "moderate": 2, "complex": 4}
VALID_TASK_TYPES = {"coding", "reasoning", "research", "creative", "analysis", "math", "other"}
VALID_TOOL_KINDS = {"search", "code_exec", "none"}

_SIMPLE_RE = re.compile(
    r"^(hi|hello|hey|thanks|thank you|ok|okay|great|cool|good morning)[\s!.?]*$",
    re.IGNORECASE,
)
_WEB_RE = re.compile(
    r"\b(latest|news|current|today|yesterday|breaking|price of|stock|weather|"
    r"who won|release|update|2024|2025|2026|recent|happened)\b",
    re.IGNORECASE,
)
_DOC_RE = re.compile(
    r"\b(my (documents?|docs?|files?|notes?|workspace|field)|the documents?|"
    r"in my (index|library)|which file)\b",
    re.IGNORECASE,
)
_CODE_RE = re.compile(
    r"\b(code|script|function|debug|python|javascript|typescript|rust|golang|"
    r"implement|program|regex|algorithm|refactor|write a (class|module|cli))\b",
    re.IGNORECASE,
)
_MATH_RE = re.compile(
    r"\b(math|calculate|compute|equation|integral|derivative|probability|"
    r"statistics|prove|theorem|matrix|solve for)\b|[0-9]\s*[\+\-\*/=]\s*[0-9]",
    re.IGNORECASE,
)
_CREATIVE_RE = re.compile(
    r"\b(write|story|poem|creative|brainstorm|name|slogan|marketing|design|"
    r"rewrite|tone|email|essay)\b",
    re.IGNORECASE,
)
_ANALYSIS_RE = re.compile(
    r"\b(compare|contrast|analy[sz]e|evaluate|trade[- ]?off|pros and cons|"
    r"recommend|decide|strategy|audit|review)\b",
    re.IGNORECASE,
)


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        if value.strip().lower() in ("1", "true", "yes", "on"):
            return True
        if value.strip().lower() in ("0", "false", "no", "off"):
            return False
    if value is None:
        return default
    return bool(value)


def _infer_task_types(query: str) -> list[str]:
    types: list[str] = []
    if _CODE_RE.search(query):
        types.append("coding")
    if _MATH_RE.search(query):
        types.append("math")
    if _WEB_RE.search(query) or _DOC_RE.search(query):
        types.append("research")
    if _CREATIVE_RE.search(query):
        types.append("creative")
    if _ANALYSIS_RE.search(query):
        types.append("analysis")
    if not types:
        types.append("reasoning" if len(query) > 80 else "other")
    return types


def _infer_tools(query: str, task_types: list[str]) -> list[str]:
    tools: list[str] = []
    if _WEB_RE.search(query) or _DOC_RE.search(query) or "research" in task_types:
        tools.append("search")
    if _CODE_RE.search(query) or "coding" in task_types or "math" in task_types:
        tools.append("code_exec")
    return tools or ["none"]


def _infer_complexity(query: str) -> str:
    text = query.strip()
    if not text or _SIMPLE_RE.match(text):
        return "trivial"
    if len(text) < 60 and not (
        _WEB_RE.search(text) or _DOC_RE.search(text) or _CODE_RE.search(text)
    ):
        return "trivial"
    words = len(text.split())
    if len(text) >= 380 or words >= 55 or text.count("?") >= 3:
        return "complex"
    return "moderate"


def fallback_decision(query: str, registry: ExpertRegistry) -> RouterDecision:
    """Deterministic safe default used when the router LLM is unusable."""
    complexity = _infer_complexity(query)
    task_types = _infer_task_types(query)
    needs_tools = _infer_tools(query, task_types)

    preferred: list[str] = []
    if "coding" in task_types:
        preferred.append("engineer")
    if "math" in task_types or "reasoning" in task_types or "analysis" in task_types:
        preferred.append("reasoner")
    if "research" in task_types:
        preferred.append("researcher")
    if "creative" in task_types:
        preferred.append("communicator")
    if complexity == "complex":
        preferred.append("skeptic")
    if not preferred:
        preferred.append("generalist")

    enabled = {expert.id for expert in registry.enabled()}
    preferred = [expert_id for expert_id in preferred if expert_id in enabled]
    if not preferred:
        preferred = [registry.default_expert().id]

    limit = COMPLEXITY_LIMITS[complexity]
    limit = max(1, min(limit, len(preferred)))
    selected_ids = preferred[:limit]
    weights = normalize_weights({expert_id: 1.0 for expert_id in selected_ids})
    return RouterDecision(
        complexity=complexity,
        task_types=task_types,
        selected_experts=[
            {"id": expert_id, "weight": weights[expert_id], "reason": "heuristic fallback"}
            for expert_id in selected_ids
        ],
        needs_critic=_as_bool(
            complexity == "complex" or bool({"coding", "math"} & set(task_types))
        ),
        needs_tools=needs_tools,
        rationale="Router model unavailable or returned invalid JSON; used deterministic heuristic.",
        fallback=True,
    )


def normalize_weights(raw: dict[str, float]) -> dict[str, float]:
    positive = {key: max(0.0, float(value)) for key, value in raw.items()}
    total = sum(positive.values())
    if total <= 0:
        equal = 1.0 / max(1, len(positive))
        return {key: equal for key in positive}
    normalized = {key: value / total for key, value in positive.items()}
    # Make the weights sum to exactly 1.0 after rounding.
    items = list(normalized.items())
    if items:
        rounded = {key: round(value, 4) for key, value in items}
        drift = round(1.0 - sum(rounded.values()), 4)
        rounded[items[-1][0]] = round(rounded[items[-1][0]] + drift, 4)
        return rounded
    return normalized


def registry_prompt(registry: ExpertRegistry) -> str:
    lines = []
    for expert in registry.enabled():
        lines.append(f"- {expert.id}: {expert.name} — {expert.as_router_entry()['description']}")
    return "\n".join(lines)


def route_hints_text(hints: dict[str, Any] | None) -> str:
    if not hints:
        return "(none)"
    parts = [f"- {key}: {value}" for key, value in hints.items() if value]
    return "\n".join(parts) or "(none)"


@dataclass
class RouterDecision:
    complexity: str
    task_types: list[str]
    selected_experts: list[dict[str, Any]]
    needs_critic: bool
    needs_tools: list[str]
    rationale: str = ""
    fallback: bool = False
    raw: str = ""
    usage: dict[str, int] = field(default_factory=dict)

    @property
    def expert_ids(self) -> list[str]:
        return [str(entry.get("id") or "") for entry in self.selected_experts]

    def to_dict(self) -> dict[str, Any]:
        return {
            "complexity": self.complexity,
            "task_types": list(self.task_types),
            "selected_experts": [dict(entry) for entry in self.selected_experts],
            "needs_critic": self.needs_critic,
            "needs_tools": list(self.needs_tools),
            "rationale": self.rationale,
            "fallback": self.fallback,
        }


def _repair_prompt(base_prompt: str, bad_output: str, error: str) -> str:
    return (
        f"{base_prompt}\n\nYour previous response was invalid.\n"
        f"Validation error: {error}\n"
        f"Previous response (truncated): {str(bad_output)[:1200]}\n\n"
        "Return ONLY a single valid JSON object matching the schema. No markdown, "
        "no commentary."
    )


def validate_decision(
    payload: Any,
    registry: ExpertRegistry,
    *,
    max_experts: int = 4,
) -> tuple[RouterDecision | None, str]:
    """Strictly validate router JSON, returning (decision, error)."""
    if not isinstance(payload, dict):
        return None, "response is not a JSON object"

    complexity = str(payload.get("complexity") or "").strip().lower()
    if complexity not in COMPLEXITY_LIMITS:
        return None, "complexity must be one of trivial, moderate, complex"

    raw_selected = payload.get("selected_experts")
    if not isinstance(raw_selected, list) or not raw_selected:
        return None, "selected_experts must be a non-empty list"

    enabled = {expert.id for expert in registry.enabled()}
    selected: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_selected:
        if not isinstance(item, dict):
            continue
        expert_id = str(item.get("id") or "").strip()
        if not expert_id or expert_id in seen or expert_id not in enabled:
            continue
        try:
            weight = float(item.get("weight", 0))
        except (TypeError, ValueError):
            weight = 0.0
        seen.add(expert_id)
        selected.append(
            {
                "id": expert_id,
                "weight": weight,
                "reason": str(item.get("reason") or "").strip()[:240],
            }
        )
    if not selected:
        return None, "no selected_experts id exists in the registry"

    limit = min(COMPLEXITY_LIMITS[complexity], max(1, int(max_experts)))
    if complexity == "trivial":
        limit = 1
    selected.sort(key=lambda entry: float(entry.get("weight") or 0.0), reverse=True)
    selected = selected[:limit]
    weights = normalize_weights(
        {str(entry["id"]): float(entry.get("weight") or 0.0) for entry in selected}
    )
    for entry in selected:
        entry["weight"] = weights[str(entry["id"])]

    raw_types = payload.get("task_types") or []
    if not isinstance(raw_types, list):
        return None, "task_types must be a list"
    task_types = [
        str(item).strip().lower()
        for item in raw_types
        if str(item).strip().lower() in VALID_TASK_TYPES
    ]

    raw_tools = payload.get("needs_tools") or []
    if not isinstance(raw_tools, list):
        return None, "needs_tools must be a list"
    tools = [str(item).strip().lower() for item in raw_tools]
    tools = [item for item in tools if item in VALID_TOOL_KINDS]
    if not tools or "none" in tools:
        tools = [] if len(tools) > 1 else ["none"]

    needs_critic = _as_bool(payload.get("needs_critic"), default=complexity == "complex")
    if complexity == "trivial":
        needs_critic = False

    return (
        RouterDecision(
            complexity=complexity,
            task_types=task_types or ["other"],
            selected_experts=selected,
            needs_critic=needs_critic,
            needs_tools=tools or ["none"],
            rationale=str(payload.get("rationale") or "").strip()[:500],
        ),
        "",
    )


class RouterHealth:
    """In-process selection counts for detecting routing collapse."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.requests = 0
        self.fallbacks = 0
        self.selection_counts: Counter[str] = Counter()
        self.last_updated = 0.0

    def record(self, decision: RouterDecision) -> None:
        with self._lock:
            self.requests += 1
            if decision.fallback:
                self.fallbacks += 1
            for expert_id in decision.expert_ids:
                if expert_id:
                    self.selection_counts[expert_id] += 1
            self.last_updated = time.time()

    def counts(self) -> Counter[str]:
        with self._lock:
            return Counter(self.selection_counts)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            total = sum(self.selection_counts.values())
            counts = dict(self.selection_counts)
            requests = self.requests
            fallbacks = self.fallbacks
            updated = self.last_updated
        shares = {key: (value / total if total else 0.0) for key, value in counts.items()}
        max_share = max(shares.values(), default=0.0)
        return {
            "requests": requests,
            "fallbacks": fallbacks,
            "selection_counts": counts,
            "selection_share": shares,
            "collapse_suspected": requests >= 10 and max_share >= 0.8,
            "last_updated": updated,
        }

    def save(self, path: Path) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(self.snapshot(), indent=2), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            pass

    def reset(self) -> None:
        with self._lock:
            self.requests = 0
            self.fallbacks = 0
            self.selection_counts.clear()
            self.last_updated = 0.0


_DEFAULT_HEALTH = RouterHealth()


def get_router_health() -> dict[str, Any]:
    return _DEFAULT_HEALTH.snapshot()


def save_router_health(path: Path) -> None:
    _DEFAULT_HEALTH.save(path)


def load_router_health(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def reset_router_health() -> None:
    _DEFAULT_HEALTH.reset()


def maybe_explore(
    decision: RouterDecision,
    registry: ExpertRegistry,
    *,
    rate: float,
    rng: random.Random | None = None,
    health: RouterHealth | None = None,
) -> RouterDecision:
    """Occasionally swap in an under-selected expert to avoid collapse.

    Disabled by default (rate 0). This is deliberately tiny: it never touches
    trivial queries and never grows beyond the complexity budget.
    """
    if rate <= 0 or decision.complexity == "trivial":
        return decision
    rng = rng or random
    if rng.random() >= rate:
        return decision
    current = set(decision.expert_ids)
    counts = (health or _DEFAULT_HEALTH).counts()
    candidates = [expert.id for expert in registry.enabled() if expert.id not in current]
    if not candidates:
        return decision
    candidates.sort(key=lambda expert_id: (counts.get(expert_id, 0), expert_id))
    chosen = candidates[0]
    limit = min(COMPLEXITY_LIMITS[decision.complexity], max(1, len(registry.enabled())))
    selected = [dict(entry) for entry in decision.selected_experts]
    if len(selected) < limit:
        selected.append({"id": chosen, "weight": 0.15, "reason": "exploration"})
    else:
        weakest = min(selected, key=lambda entry: float(entry.get("weight") or 0.0))
        selected[selected.index(weakest)] = {
            "id": chosen,
            "weight": float(weakest.get("weight") or 0.0),
            "reason": "exploration",
        }
    weights = normalize_weights(
        {str(entry["id"]): float(entry.get("weight") or 0.0) for entry in selected}
    )
    for entry in selected:
        entry["weight"] = weights[str(entry["id"])]
    return replace(decision, selected_experts=selected)


CacheKey = tuple[str, int, tuple[str, ...], str]

_CACHE: dict[CacheKey, tuple[float, RouterDecision]] = {}
_CACHE_LOCK = threading.Lock()


def _cache_key(query: str, max_experts: int, registry: ExpertRegistry) -> CacheKey:
    return (
        re.sub(r"\s+", " ", query.strip().lower()),
        int(max_experts),
        tuple(sorted(registry.experts)),
        str(registry.path or ""),
    )


def _cache_get(key: CacheKey, ttl: float) -> RouterDecision | None:
    if ttl <= 0:
        return None
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if entry is None:
            return None
        stamp, decision = entry
        if time.time() - stamp > ttl:
            _CACHE.pop(key, None)
            return None
        return replace(
            decision, selected_experts=[dict(item) for item in decision.selected_experts]
        )


def _cache_put(key: CacheKey, decision: RouterDecision) -> None:
    with _CACHE_LOCK:
        if len(_CACHE) > 512:
            _CACHE.clear()
        _CACHE[key] = (
            time.time(),
            replace(decision, selected_experts=[dict(item) for item in decision.selected_experts]),
        )


def clear_router_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


def route_request(
    query: str,
    registry: ExpertRegistry,
    *,
    ollama_url: str,
    model: str,
    history: str = "",
    route_hints: dict[str, Any] | None = None,
    max_experts: int = 4,
    llm_fn: Callable[..., dict[str, Any]] | None = None,
    use_cache: bool = True,
    cache_ttl: float = 300.0,
    repair_attempts: int = 1,
    exploration_rate: float = 0.0,
    rng: random.Random | None = None,
    health: RouterHealth | None = None,
) -> tuple[RouterDecision, dict[str, int]]:
    """Route one request. Always returns a usable decision."""
    llm_fn = llm_fn or llm_chat_safe
    health = health or _DEFAULT_HEALTH
    key = _cache_key(query, max_experts, registry)

    # Time-sensitive queries are not safe to cache: "latest news" changes.
    safe_cache = use_cache and not _WEB_RE.search(query)
    if safe_cache:
        cached = _cache_get(key, cache_ttl)
        if cached is not None:
            decision = maybe_explore(
                cached, registry, rate=exploration_rate, rng=rng, health=health
            )
            health.record(decision)
            return decision, {}

    prompt = render_prompt(
        "router.md",
        registry=registry_prompt(registry),
        max_experts=max(1, int(max_experts)),
        route_hints=route_hints_text(route_hints),
        history=history or "(none)",
        query=query,
    )

    usage: dict[str, int] = {}
    decision: RouterDecision | None = None
    last_output = ""
    last_error = "unknown validation error"
    attempts = max(1, int(repair_attempts) + 1)
    for attempt in range(attempts):
        result = llm_fn(
            [{"role": "user", "content": prompt}],
            model,
            ollama_url,
            format="json",
            temperature=0.0,
            num_predict=700,
            read_timeout=45.0,
            error_prefix="[router error",
        )
        if isinstance(result.get("usage"), dict) and result["usage"]:
            usage = dict(result["usage"])
        last_output = str(result.get("content") or "")
        parsed = extract_json(last_output)
        candidate, error = validate_decision(parsed, registry, max_experts=max_experts)
        if candidate is not None:
            decision = candidate
            break
        last_error = error
        if attempt + 1 < attempts:
            prompt = _repair_prompt(prompt, last_output, error)

    if decision is None:
        decision = fallback_decision(query, registry)
        decision.raw = last_output[:4000]
        decision.usage = usage
        # The fallback is valid, but make the reason visible in the trace.
        decision.rationale = f"Router fallback: {last_error}. {decision.rationale}".strip()
    else:
        decision.raw = last_output[:4000]
        decision.usage = usage
        if safe_cache:
            _cache_put(key, decision)

    decision = maybe_explore(decision, registry, rate=exploration_rate, rng=rng, health=health)
    health.record(decision)
    return decision, usage
