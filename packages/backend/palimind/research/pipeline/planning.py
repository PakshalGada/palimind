"""Plan normalization and follow-up question construction."""

from __future__ import annotations

from palimind.research.pipeline.registry import normalize_query
from palimind.research.pipeline.schema import validate_plan


def legacy_plan(plan: dict) -> list[dict]:
    """Convert the internal plan to the plan-review UI shape."""
    return [
        {
            "subtopic_id": item.get("id", index + 1),
            "title": item.get("title", f"Research Area {index + 1}"),
            "research_question": item.get("objective", ""),
            "search_queries": list(item.get("search_queries") or []),
            "tool_budget": item.get("tool_budget", 0),
            "output_format": item.get("output_format", ""),
            "boundaries": item.get("boundaries", ""),
            "preferred_sources": item.get("preferred_sources", []),
        }
        for index, item in enumerate(plan.get("sub_questions", []))
    ]


def from_legacy_plan(
    legacy: list[dict], *, max_subagents: int, default_tool_budget: int
) -> dict:
    normalized, _ = validate_plan(
        list(legacy or []),
        max_subagents=max_subagents,
        max_rounds=1,
        default_tool_budget=default_tool_budget,
    )
    return normalized


def fallback_plan(query: str, num_subtopics: int, default_tool_budget: int) -> dict:
    questions = []
    for index in range(max(1, num_subtopics)):
        questions.append(
            {
                "id": index + 1,
                "title": f"Research Area {index + 1}",
                "objective": f"Investigate aspect {index + 1} of: {query}",
                "output_format": "Well-sourced claims with dates and figures.",
                "preferred_sources": ["primary", "secondary"],
                "boundaries": "Stay within this aspect and avoid other planned areas.",
                "tool_budget": default_tool_budget,
                "search_queries": [query],
            }
        )
    return {
        "complexity": "comparison" if len(questions) > 1 else "simple",
        "effort": {
            "subagents": len(questions),
            "tool_calls_per_agent": default_tool_budget,
            "max_rounds": 1,
        },
        "assumptions": [],
        "sub_questions": questions,
    }


def dedupe_questions(questions: list[dict], existing: set[str]) -> list[dict]:
    out: list[dict] = []
    for question in questions:
        key = normalize_query(f"{question.get('title', '')} {question.get('objective', '')}")
        if not key or key in existing:
            continue
        existing.add(key)
        out.append(question)
    return out


def follow_up_questions(
    *,
    gaps: list[str],
    conflicts: list[str],
    start_id: int,
    remaining: int,
    tool_budget: int,
) -> list[dict]:
    signals: list[tuple[str, str]] = []
    for gap in gaps:
        signals.append(("gap", gap))
    for conflict in conflicts:
        signals.append(("conflict", conflict))
    out: list[dict] = []
    for kind, signal in signals[:remaining]:
        text = str(signal or "").strip()
        if not text:
            continue
        title = f"Follow-up: {text[:80]}"
        out.append(
            {
                "id": start_id + len(out),
                "title": title,
                "objective": (
                    f"Resolve this open {kind} for the original research question: {text}"
                ),
                "output_format": (
                    "Direct answer to the open question, or a clear statement that it "
                    "cannot be verified."
                ),
                "preferred_sources": ["primary", "official", "academic", "news"],
                "boundaries": "Only address this open item; do not repeat already-covered areas.",
                "tool_budget": tool_budget,
                "search_queries": [text[:240]],
            }
        )
    return out
