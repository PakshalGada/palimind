"""Conditional critic for the MoE v2 pipeline."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from palimind.llm.mixture_of_expert.llm import llm_chat_safe
from palimind.llm.mixture_of_expert.prompt_store import render_prompt
from palimind.llm.mixture_of_expert.structured import (
    coerce_str_list,
    extract_json,
)

VALID_VERDICTS = {"sound", "minor_issues", "major_issues", "unusable"}
VALID_RISKS = {"low", "medium", "high"}


def _clip(text: str, limit: int) -> str:
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 40)] + f"\n… [{len(value) - limit} chars elided]"


def format_experts_for_critic(
    expert_results: list[dict[str, Any]], *, per_expert_chars: int = 3500
) -> str:
    sections: list[str] = []
    for result in expert_results:
        sections.append(
            "\n".join(
                [
                    f"--- {result.get('id')} ({result.get('name')}) ---",
                    f"confidence: {result.get('confidence')}",
                    _clip(str(result.get("answer") or ""), per_expert_chars),
                    "key_points: " + " | ".join(result.get("key_points") or []),
                    "uncertainties: " + " | ".join(result.get("uncertainties") or []),
                ]
            )
        )
    return "\n\n".join(sections) or "(no usable expert answers)"


def normalize_critic(payload: Any, valid_ids: set[str]) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    raw_per = payload.get("per_expert")
    if not isinstance(raw_per, list):
        return None
    per_expert: list[dict[str, Any]] = []
    for item in raw_per:
        if not isinstance(item, dict):
            continue
        expert_id = str(item.get("id") or "").strip()
        if expert_id not in valid_ids:
            continue
        verdict = str(item.get("verdict") or "").strip().lower()
        if verdict not in VALID_VERDICTS:
            verdict = "minor_issues"
        per_expert.append(
            {
                "id": expert_id,
                "verdict": verdict,
                "issues": coerce_str_list(item.get("issues")),
                "verified_claims": coerce_str_list(item.get("verified_claims")),
            }
        )

    raw_conflicts = payload.get("conflicts")
    conflicts: list[dict[str, Any]] = []
    if isinstance(raw_conflicts, list):
        for item in raw_conflicts:
            if not isinstance(item, dict):
                continue
            point = str(item.get("point") or "").strip()
            if not point:
                continue
            positions = item.get("positions")
            if not isinstance(positions, dict):
                positions = {}
            conflicts.append(
                {
                    "point": point[:500],
                    "positions": {str(key): str(value)[:800] for key, value in positions.items()},
                    "better_supported": str(item.get("better_supported") or "unclear").strip()[
                        :120
                    ],
                    "why": str(item.get("why") or "").strip()[:600],
                }
            )

    risk = str(payload.get("overall_risk") or "").strip().lower()
    if risk not in VALID_RISKS:
        risk = "medium"
    return {
        "per_expert": per_expert,
        "agreements": coerce_str_list(payload.get("agreements")),
        "conflicts": conflicts,
        "gaps": coerce_str_list(payload.get("gaps")),
        "overall_risk": risk,
        "fallback": False,
    }


def fallback_critic(reason: str) -> dict[str, Any]:
    return {
        "per_expert": [],
        "agreements": [],
        "conflicts": [],
        "gaps": [reason],
        "overall_risk": "medium",
        "fallback": True,
    }


def critic_needs_refinement(critic: dict[str, Any]) -> bool:
    if not isinstance(critic, dict):
        return False
    if critic.get("overall_risk") == "high":
        return True
    if critic.get("conflicts") or critic.get("gaps"):
        return True
    for item in critic.get("per_expert") or []:
        if not isinstance(item, dict):
            continue
        if item.get("verdict") in ("major_issues", "unusable"):
            return True
        if item.get("issues"):
            return True
    return False


def critic_has_conflicts(critic: dict[str, Any]) -> bool:
    return bool(isinstance(critic, dict) and critic.get("conflicts"))


def run_critic(
    query: str,
    expert_results: list[dict[str, Any]],
    *,
    model: str,
    ollama_url: str,
    llm_fn: Callable[..., dict[str, Any]] | None = None,
    repair_attempts: int = 1,
    usage_cb: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    """Evaluate expert answers. Never raises; returns a safe fallback."""
    llm_fn = llm_fn or llm_chat_safe
    valid_ids = {str(result.get("id") or "") for result in expert_results}
    prompt = render_prompt(
        "critic.md",
        query=query,
        experts=format_experts_for_critic(expert_results),
    )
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
            num_predict=1200,
            read_timeout=90.0,
            error_prefix="[critic error",
        )
        if usage_cb is not None and isinstance(result.get("usage"), dict):
            usage_cb(result["usage"])
        last_output = str(result.get("content") or "")
        parsed = extract_json(last_output)
        normalized = normalize_critic(parsed, valid_ids)
        if normalized is not None:
            normalized["raw"] = last_output[:4000]
            return normalized
        last_error = "critic response did not match the required JSON schema"
        if attempt + 1 < attempts:
            prompt = (
                f"{prompt}\n\nYour previous response was invalid ({last_error}). "
                f"Previous response (truncated): {last_output[:1000]}\n"
                "Return ONLY valid JSON matching the schema."
            )
    fallback = fallback_critic(f"Critic output invalid: {last_error}")
    fallback["raw"] = last_output[:4000]
    return fallback


def critic_verdicts_text(critic: dict[str, Any]) -> str:
    lines = []
    for item in critic.get("per_expert") or []:
        if isinstance(item, dict):
            issues = "; ".join(item.get("issues") or [])
            lines.append(f"- {item.get('id')}: {item.get('verdict')} {issues}".strip())
    return "\n".join(lines) or "(no per-expert verdicts)"
