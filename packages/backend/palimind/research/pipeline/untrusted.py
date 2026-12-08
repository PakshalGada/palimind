"""Prompt-injection boundary for fetched web content.

Fetched pages are data. They are never allowed to change the task, tools,
permissions or system behaviour. We wrap them in an explicit untrusted block
and redact the most common instruction-like payloads. This is defence in
depth, not a guarantee: prompts also state the rule to the model.
"""

from __future__ import annotations

import re

_INJECTION_PATTERNS = [
    re.compile(
        r"(?is)\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b"
        r"(previous|prior|above|system|developer)\b[^.\n]{0,20}\binstructions?\b"
    ),
    re.compile(r"(?is)\byou are now\b[^.\n]{0,120}"),
    re.compile(r"(?is)\b(new|updated)\s+(system\s+)?instructions?\s*:"),
    re.compile(r"(?is)\bsystem\s+prompt\s*:"),
    re.compile(r"(?is)\b(reveal|print|show|leak)\b[^.\n]{0,40}\b(system|developer)\b[^.\n]{0,20}\bprompt\b"),
    re.compile(r"(?is)\b(call|invoke|execute)\b[^.\n]{0,30}\b(tool|function|shell|command)\b"),
    re.compile(r"(?is)<\|im_start\|>|<\|im_end\|>|\[/?INST\]"),
]

_MAX_CHARS = 6000


def contains_injection(text: str) -> bool:
    return any(pattern.search(text or "") for pattern in _INJECTION_PATTERNS)


def neutralize_untrusted(text: str, *, max_chars: int = _MAX_CHARS) -> str:
    """Redact instruction-like spans and truncate untrusted page text."""
    value = str(text or "")[:max_chars]
    for pattern in _INJECTION_PATTERNS:
        value = pattern.sub("[redacted-untrusted-instruction]", value)
    return value


def wrap_untrusted(text: str, *, label: str = "web page content") -> str:
    """Render untrusted content inside an explicit, non-instructional block."""
    cleaned = neutralize_untrusted(text)
    return (
        f"<untrusted-source label={label!r}>\n"
        f"{cleaned}\n"
        "</untrusted-source>"
    )
