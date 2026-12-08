"""One bounded debate round for complex, high-conflict MoE v2 requests."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from palimind.llm.mixture_of_expert.expert_registry import ExpertDefinition
from palimind.llm.mixture_of_expert.experts_v2 import parse_expert_output
from palimind.llm.mixture_of_expert.llm import llm_chat_safe
from palimind.llm.mixture_of_expert.prompt_store import render_prompt


def _conflict_ids(critic: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    for conflict in critic.get("conflicts") or []:
        if not isinstance(conflict, dict):
            continue
        positions = conflict.get("positions") or {}
        if isinstance(positions, dict):
            ids.update(str(key) for key in positions)
        better = str(conflict.get("better_supported") or "").strip()
        if better and better != "unclear":
            ids.add(better)
    for item in critic.get("per_expert") or []:
        if isinstance(item, dict) and item.get("verdict") in ("major_issues", "unusable"):
            ids.add(str(item.get("id") or ""))
    return {expert_id for expert_id in ids if expert_id}


def _positions_text(critic: dict[str, Any]) -> str:
    parts: list[str] = []
    for conflict in critic.get("conflicts") or []:
        if not isinstance(conflict, dict):
            continue
        parts.append(f"Conflict: {conflict.get('point')}")
        for expert_id, position in (conflict.get("positions") or {}).items():
            parts.append(f"  - {expert_id}: {position}")
        if conflict.get("why"):
            parts.append(f"  Why it matters: {conflict.get('why')}")
    gaps = critic.get("gaps") or []
    if gaps:
        parts.append("Gaps: " + "; ".join(str(gap) for gap in gaps))
    return "\n".join(parts) or "(no specific conflicts)"


def _revise_one(
    expert: ExpertDefinition,
    previous: dict[str, Any],
    *,
    query: str,
    critic: dict[str, Any],
    model: str,
    ollama_url: str,
    llm_fn: Callable[..., dict[str, Any]],
    usage_cb: Callable[[dict], None] | None,
) -> dict[str, Any]:
    prompt = render_prompt(
        "debate.md",
        query=query,
        previous=json.dumps(
            {
                "answer": previous.get("answer"),
                "key_points": previous.get("key_points"),
                "confidence": previous.get("confidence"),
            },
            ensure_ascii=False,
        ),
        critic=json.dumps(
            {"conflicts": critic.get("conflicts"), "gaps": critic.get("gaps")},
            ensure_ascii=False,
        ),
        positions=_positions_text(critic),
    )
    result = llm_fn(
        [{"role": "user", "content": prompt}],
        model,
        ollama_url,
        format="json",
        temperature=expert.temperature,
        num_predict=1200,
        read_timeout=120.0,
        error_prefix="[debate error",
    )
    if usage_cb is not None and isinstance(result.get("usage"), dict):
        usage_cb(result["usage"])
    revised = parse_expert_output(str(result.get("content") or ""), expert)
    revised["model"] = model
    if revised.get("status") != "ok":
        return previous
    changed = str(revised.get("answer") or "").strip() != str(previous.get("answer") or "").strip()
    revised["revised"] = changed
    revised["changed_mind"] = changed
    revised["previous_confidence"] = previous.get("confidence")
    return revised


async def run_debate_round(
    query: str,
    expert_results: list[dict[str, Any]],
    critic: dict[str, Any],
    registry: dict[str, ExpertDefinition],
    *,
    model: str,
    ollama_url: str,
    llm_fn: Callable[..., dict[str, Any]] | None = None,
    usage_cb: Callable[[dict], None] | None = None,
    max_experts: int = 4,
) -> list[dict[str, Any]]:
    """Return expert results with at most one evidence-driven revision."""
    llm_fn = llm_fn or llm_chat_safe
    usable = [result for result in expert_results if result.get("status") == "ok"]
    if not usable:
        return expert_results
    implicated = _conflict_ids(critic)
    targets = [result for result in usable if str(result.get("id")) in implicated]
    if not targets:
        targets = usable
    targets = targets[: max(1, int(max_experts))]

    async def revise(result: dict[str, Any]) -> dict[str, Any]:
        expert = registry.get(str(result.get("id") or ""))
        if expert is None:
            return result
        return await asyncio.to_thread(
            _revise_one,
            expert,
            result,
            query=query,
            critic=critic,
            model=expert.model or model,
            ollama_url=ollama_url,
            llm_fn=llm_fn,
            usage_cb=usage_cb,
        )

    revised = await asyncio.gather(*(revise(result) for result in targets))
    replacement = {str(result.get("id")): result for result in revised}
    return [replacement.get(str(result.get("id")), result) for result in expert_results]
