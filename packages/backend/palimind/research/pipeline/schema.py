"""JSON extraction, schema validation and normalization for research agents.

Agent output is untrusted text. Every parser here is defensive: it never
raises on malformed input, it returns explicit validation errors instead, and
normalizers clamp sizes/counts so a misbehaving model cannot blow up a run.
"""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.DOTALL)
_CONFIDENCE = {"high", "medium", "low"}


def _strip_fences(text: str) -> str:
    match = _FENCE_RE.search(text or "")
    return (match.group(1) if match else text or "").strip()


def _balanced_candidate(text: str) -> str:
    """Return the first balanced JSON object/array found in *text*."""
    start = min(
        (pos for pos in (text.find("{"), text.find("[")) if pos >= 0),
        default=-1,
    )
    if start < 0:
        return ""
    opening = text[start]
    closing = "}" if opening == "{" else "]"
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == opening:
            depth += 1
        elif char == closing:
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return ""


def extract_json(text: str) -> Any:
    """Best-effort JSON value from a model response (never raises)."""
    raw = str(text or "").strip()
    if not raw:
        return None
    candidates = [raw, _strip_fences(raw), _balanced_candidate(_strip_fences(raw))]
    for candidate in candidates:
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        except (json.JSONDecodeError, TypeError):
            continue
    return None


def _list(value: Any, limit: int = 12) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        value = [value]
    return value[:limit]


def _str(value: Any, limit: int = 2000) -> str:
    return str(value or "").strip()[:limit]


def _int(value: Any, default: int, minimum: int = 1, maximum: int = 100) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def validate_clarifier(data: Any) -> tuple[dict, list[str]]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return {"clarify": False, "refined_query": "", "assumptions": [], "question": ""}, [
            "clarifier output is not an object"
        ]
    clarify = bool(data.get("clarify"))
    refined = _str(data.get("refined_query"), 4000)
    question = _str(data.get("question"), 500) if clarify else ""
    assumptions = [_str(item, 500) for item in _list(data.get("assumptions"), 8)]
    assumptions = [item for item in assumptions if item]
    if clarify and not question:
        errors.append("clarify=true without a question")
        clarify = False
    return {
        "clarify": clarify,
        "refined_query": refined,
        "assumptions": assumptions,
        "question": question,
    }, errors


def validate_plan(
    data: Any,
    *,
    max_subagents: int,
    max_rounds: int,
    default_tool_budget: int,
    query: str = "",
) -> tuple[dict, list[str]]:
    """Normalize a planner response into the internal plan shape.

    Accepts both the new object (``sub_questions``) and the legacy list used by
    earlier deep-research versions, so old prompts/tests remain valid.
    """
    errors: list[str] = []
    complexity = "comparison"
    assumptions: list[str] = []
    effort: dict[str, Any] = {}
    raw_questions: list[Any] = []

    if isinstance(data, dict):
        complexity = _str(data.get("complexity"), 40).lower() or complexity
        if complexity not in {"simple", "comparison", "broad"}:
            complexity = "comparison"
        assumptions = [_str(item, 500) for item in _list(data.get("assumptions"), 8)]
        assumptions = [item for item in assumptions if item]
        effort = data.get("effort") if isinstance(data.get("effort"), dict) else {}
        raw_questions = _list(data.get("sub_questions") or data.get("subtopics"), max_subagents)
    elif isinstance(data, list):
        raw_questions = data[:max_subagents]
    else:
        return _empty_plan(complexity, query), ["planner output is neither an object nor a list"]

    questions: list[dict] = []
    seen_titles: set[str] = set()
    for index, item in enumerate(raw_questions, start=1):
        if not isinstance(item, dict):
            continue
        title = _str(item.get("title"), 160) or f"Research Area {index}"
        title_key = title.lower()
        if title_key in seen_titles:
            continue
        seen_titles.add(title_key)
        objective = _str(
            item.get("objective") or item.get("research_question") or item.get("task"), 1500
        )
        if not objective:
            objective = f"Investigate aspect {index} of: {query}"
        queries = [
            _str(value, 300)
            for value in _list(item.get("search_queries") or item.get("queries"), 6)
        ]
        queries = [value for value in queries if value]
        preferred = _list(item.get("preferred_sources") or item.get("source_types"), 6)
        questions.append(
            {
                "id": _int(item.get("id") or item.get("subtopic_id"), index, 1, 999),
                "title": title,
                "objective": objective,
                "output_format": _str(item.get("output_format"), 800),
                "preferred_sources": [_str(value, 60) for value in preferred if _str(value)],
                "boundaries": _str(item.get("boundaries"), 800),
                "tool_budget": _int(
                    item.get("tool_budget"), default_tool_budget, 1, default_tool_budget
                ),
                "search_queries": queries,
            }
        )
        if len(questions) >= max_subagents:
            break

    if not questions:
        errors.append("planner produced no usable sub-questions")
        return _empty_plan(complexity, query), errors

    # Stable, unique IDs after any duplicate/malformed input.
    for index, question in enumerate(questions, start=1):
        question["id"] = index

    requested = _int(
        effort.get("subagents"), len(questions), 1, max_subagents
    )
    if requested < len(questions):
        questions = questions[:requested]
    if len(questions) != requested:
        errors.append(f"planner requested {requested} subagents but produced {len(questions)}")

    rounds = _int(effort.get("max_rounds"), max_rounds, 1, max_rounds)
    return {
        "complexity": complexity,
        "effort": {
            "subagents": len(questions),
            "tool_calls_per_agent": _int(
                effort.get("tool_calls_per_agent"), default_tool_budget, 1, default_tool_budget
            ),
            "max_rounds": rounds,
        },
        "assumptions": assumptions,
        "sub_questions": questions,
    }, errors


def _empty_plan(complexity: str, query: str) -> dict:
    return {
        "complexity": complexity,
        "effort": {"subagents": 0, "tool_calls_per_agent": 0, "max_rounds": 0},
        "assumptions": [],
        "sub_questions": [],
    }


def validate_subagent(data: Any, *, objective: str = "") -> tuple[dict, list[str]]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return {
            "objective": objective,
            "findings": [],
            "sources": [],
            "conflicts": [],
            "gaps": ["subagent returned no structured JSON"],
            "queries_used": [],
        }, ["subagent output is not an object"]

    findings: list[dict] = []
    for item in _list(data.get("findings"), 40):
        if not isinstance(item, dict):
            continue
        claim = _str(item.get("claim") or item.get("finding"), 1200)
        if not claim:
            continue
        confidence = _str(item.get("confidence"), 20).lower()
        findings.append(
            {
                "claim": claim,
                "source_id": _str(item.get("source_id") or item.get("source"), 20),
                "evidence": _str(item.get("evidence") or item.get("quote"), 800),
                "confidence": confidence if confidence in _CONFIDENCE else "medium",
            }
        )

    sources: list[dict] = []
    for item in _list(data.get("sources"), 40):
        if not isinstance(item, dict):
            continue
        url = _str(item.get("url"), 2000)
        title = _str(item.get("title"), 500)
        if not url and not title:
            continue
        sources.append(
            {
                "id": _str(item.get("id") or item.get("source_id"), 20),
                "url": url,
                "title": title or url,
                "publisher": _str(item.get("publisher") or item.get("domain"), 200),
                "date": _str(item.get("date") or item.get("published"), 80),
                "type": _str(item.get("type"), 40).lower() or "secondary",
            }
        )

    conflicts = [
        _str(item, 800) for item in _list(data.get("conflicts"), 10) if _str(item)
    ]
    gaps = [_str(item, 800) for item in _list(data.get("gaps"), 10) if _str(item)]
    queries = [
        _str(item, 300) for item in _list(data.get("queries_used"), 20) if _str(item)
    ]
    if not findings:
        errors.append("subagent returned no findings")
        gaps.append("No supported findings were returned for this objective.")
    return {
        "objective": _str(data.get("objective"), 1500) or objective,
        "findings": findings,
        "sources": sources,
        "conflicts": conflicts,
        "gaps": gaps,
        "queries_used": queries,
    }, errors


def validate_verdict(data: Any) -> tuple[dict, list[str]]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return {"verdict": "pass", "issues": [], "coverage_gaps": []}, [
            "verifier output is not an object"
        ]
    verdict = _str(data.get("verdict"), 20).lower()
    if verdict not in {"pass", "revise"}:
        verdict = "revise" if data.get("issues") else "pass"
    issues: list[dict] = []
    for item in _list(data.get("issues"), 30):
        if not isinstance(item, dict):
            continue
        claim = _str(item.get("claim"), 800)
        fix = _str(item.get("fix"), 800)
        problem = _str(item.get("problem"), 60).lower() or "unsupported"
        if claim or fix:
            issues.append({"claim": claim, "problem": problem, "fix": fix})
    coverage = [
        _str(item, 500) for item in _list(data.get("coverage_gaps"), 10) if _str(item)
    ]
    if verdict == "pass" and issues:
        verdict = "revise"
    return {"verdict": verdict, "issues": issues, "coverage_gaps": coverage}, errors


def plan_summary(plan: dict) -> str:
    lines = [f"Complexity: {plan.get('complexity', 'unknown')}"]
    for question in plan.get("sub_questions", []):
        lines.append(
            f"- [{question.get('id')}] {question.get('title')}: {question.get('objective')}"
        )
    return "\n".join(lines)


def findings_for_prompt(outputs: list[dict]) -> str:
    """Compact JSON for writer/verifier prompts: no raw page dumps."""
    compact: list[dict] = []
    for output in outputs:
        compact.append(
            {
                "sub_question": output.get("title") or output.get("objective"),
                "objective": output.get("objective", ""),
                "claims": output.get("findings", []),
                "conflicts": output.get("conflicts", []),
                "gaps": output.get("gaps", []),
            }
        )
    return json.dumps(compact, ensure_ascii=False, indent=2)[:24000]


def issues_for_prompt(issues: list[dict], coverage_gaps: list[str]) -> str:
    lines = []
    for issue in issues:
        lines.append(
            f"- Claim: {issue.get('claim', '')}\n"
            f"  Problem: {issue.get('problem', '')}\n"
            f"  Fix: {issue.get('fix', '')}"
        )
    for gap in coverage_gaps:
        lines.append(f"- Missing coverage: {gap}")
    return "\n".join(lines)
