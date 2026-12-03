"""Deterministic query classification for FlashAsk.

No model is called here. The shape of the question decides how much retrieval
and generation it deserves, so the common lookup path never pays for a planner.
"""

from __future__ import annotations

import re
from typing import Any, Literal

QueryKind = Literal["lookup", "explain", "compare"]

_COMPARE_RE = re.compile(
    r"\b(compare|comparison|versus|vs\.?|difference between|differences between|"
    r"contrast|both|which is better|trade-?offs?)\b",
    re.IGNORECASE,
)
_LOOKUP_RE = re.compile(
    r"\b(how many|how much|how long|how often|when|what year|what date|what time|"
    r"who|whom|whose|where|which|what is the (?:name|number|price|cost|rate|"
    r"percentage|deadline|date)|price|cost|fee|percentage|percent|deadline|"
    r"effective date|version|model number|serial)\b",
    re.IGNORECASE,
)
_MULTI_RE = re.compile(r"\?[^\?]*\?", re.DOTALL)

_BUDGETS: dict[str, dict[str, int]] = {
    "lookup": {"limit": 3, "passages": 3, "context_tokens": 500, "output_tokens": 220},
    "explain": {"limit": 6, "passages": 6, "context_tokens": 1_200, "output_tokens": 360},
    "compare": {"limit": 8, "passages": 8, "context_tokens": 1_800, "output_tokens": 480},
}


def classify_query(query: str) -> dict[str, Any]:
    """Return ``kind``, retrieval/generation budgets and a few signals."""
    text = (query or "").strip()
    lowered = text.lower()
    signals: list[str] = []

    kind: QueryKind = "explain"
    if _COMPARE_RE.search(lowered):
        kind = "compare"
        signals.append("compare")
    elif _LOOKUP_RE.search(lowered):
        kind = "lookup"
        signals.append("lookup")
    if _MULTI_RE.search(text):
        kind = "compare"
        signals.append("multi-question")
    has_digit = any(ch.isdigit() for ch in text)
    if has_digit:
        signals.append("contains-digit")
    # "What was revenue in 2023?" is a factual lookup even though it does not
    # use one of the explicit lookup phrasings.
    if (
        kind == "explain"
        and has_digit
        and not re.match(r"^(why|how)\b", lowered)
        and re.search(
            r"\b(revenue|total|amount|number|price|cost|rate|percentage|percent|"
            r"headcount|count|valuation|budget|salary)\b",
            lowered,
        )
    ):
        kind = "lookup"
        signals.append("metric-with-value")
    # Direct factual questions get the extractive lane. The confidence gate
    # still falls back to the model when no single sentence answers them.
    if kind == "explain" and re.match(r"^(what|which|who|where|when)\b", lowered):
        kind = "lookup"
        signals.append("factual-wh")
    if re.search(r'"[^"]{2,}"', text):
        signals.append("quoted-phrase")

    budget = dict(_BUDGETS[kind])
    if "quoted-phrase" in signals:
        budget["context_tokens"] = min(budget["context_tokens"], 900)
    return {
        "kind": kind,
        "signals": signals,
        "limit": budget["limit"],
        "passages": budget["passages"],
        "context_tokens": budget["context_tokens"],
        "output_tokens": budget["output_tokens"],
    }


def normalize_query(query: str) -> str:
    """Canonical cache key: case, whitespace and trailing punctuation folded."""
    text = re.sub(r"\s+", " ", (query or "").strip().lower())
    return text.rstrip(" ?.!")
