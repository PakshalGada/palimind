"""Small, dependency-free helpers for structured LLM output.

Every stage in the v2 pipeline validates JSON. One repair attempt is allowed;
callers decide whether to fall back afterwards. Nothing here raises on malformed
model output.
"""

from __future__ import annotations

import json
import re
from typing import Any

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def extract_json(text: str) -> Any | None:
    """Parse the first JSON value in *text*, tolerating fences and prose."""
    cleaned = _FENCE_RE.sub("", str(text or "").strip()).strip()
    if not cleaned:
        return None
    try:
        return json.loads(cleaned)
    except (json.JSONDecodeError, TypeError):
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start = cleaned.find(opener)
        if start == -1:
            continue
        end = cleaned.rfind(closer)
        if end <= start:
            continue
        try:
            return json.loads(cleaned[start : end + 1])
        except (json.JSONDecodeError, TypeError):
            continue
    return None


def coerce_str_list(value: Any, *, limit: int = 12, max_chars: int = 500) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, int, float, bool)):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    result: list[str] = []
    for item in value[:limit]:
        text = str(item).strip()
        if text:
            result.append(text[:max_chars])
    return result


def clamp_confidence(value: Any, default: float = 0.5) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number:  # NaN
        return default
    return min(1.0, max(0.0, number))
