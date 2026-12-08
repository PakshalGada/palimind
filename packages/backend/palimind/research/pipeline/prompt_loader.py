"""Versioned prompt loading for the research pipeline.

Prompts live in ``prompts/<version>/<role>.md`` so they can be reviewed,
diffed and rolled back independently of code. Placeholders use double braces
(``{{query}}``) so JSON examples inside a prompt need no escaping.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from palimind.settings import DR_PROMPT_VERSION

PROMPT_ROOT = Path(__file__).resolve().parent / "prompts"

_PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class PromptNotFound(RuntimeError):
    """Raised when a role/version prompt file is missing."""


def current_date() -> str:
    return datetime.now(UTC).date().isoformat()


def prompt_path(role: str, version: str | None = None) -> Path:
    safe_role = re.sub(r"[^a-z0-9_]+", "", str(role).lower())
    safe_version = re.sub(r"[^a-zA-Z0-9_.-]+", "", str(version or DR_PROMPT_VERSION))
    return PROMPT_ROOT / safe_version / f"{safe_role}.md"


@lru_cache(maxsize=64)
def _read_cached(path: str, mtime_ns: int) -> str:
    # mtime participates in the cache key so editing a prompt in development
    # takes effect without restarting the process.
    return Path(path).read_text(encoding="utf-8")


def load_prompt(role: str, version: str | None = None) -> str:
    path = prompt_path(role, version)
    if not path.exists():
        raise PromptNotFound(f"prompt '{role}' not found at {path}")
    stat = path.stat()
    return _read_cached(str(path), stat.st_mtime_ns)


def render_prompt(role: str, version: str | None = None, **values: object) -> str:
    """Render a prompt, injecting the current date by default."""
    template = load_prompt(role, version)
    data: dict[str, object] = {"current_date": current_date(), **values}
    return _PLACEHOLDER_RE.sub(
        lambda match: str(data.get(match.group(1), match.group(0))), template
    )


def prompt_fingerprint(role: str, version: str | None = None) -> dict[str, object]:
    """Small, loggable descriptor for a prompt (no prompt text)."""
    path = prompt_path(role, version)
    text = load_prompt(role, version)
    return {
        "role": role,
        "version": version or DR_PROMPT_VERSION,
        "path": str(path),
        "bytes": len(text.encode("utf-8")),
        "date": current_date(),
    }
