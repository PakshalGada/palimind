"""Versioned prompt files for the MoE v2 pipeline.

Prompts live in ``palimind/llm/mixture_of_expert/prompts`` as Markdown so they
can be reviewed, diffed and versioned independently of code. Templates use
``{{placeholder}}`` tokens; JSON braces inside the prompt are left untouched.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
_VERSION_RE = re.compile(r"<!--\s*version:\s*(\d+)\s*-->")
_TOKEN_RE = re.compile(r"\{\{(\w+)\}\}")


def _safe_prompt_path(name: str, base_dir: Path | None = None) -> Path:
    base = (base_dir or PROMPTS_DIR).resolve()
    candidate = (base / name).resolve()
    if base not in candidate.parents and candidate != base:
        raise ValueError(f"prompt path escapes prompt directory: {name}")
    return candidate


@lru_cache(maxsize=128)
def load_prompt(name: str, base_dir: str | None = None) -> str:
    """Load a prompt file by relative name (e.g. ``router.md``)."""
    path = _safe_prompt_path(name, Path(base_dir) if base_dir else None)
    return path.read_text(encoding="utf-8")


def prompt_version(name: str, base_dir: str | None = None) -> int:
    match = _VERSION_RE.search(load_prompt(name, base_dir))
    return int(match.group(1)) if match else 0


def render_prompt(name: str, *, base_dir: str | None = None, **values: object) -> str:
    """Render ``{{token}}`` placeholders without touching JSON braces."""
    text = load_prompt(name, base_dir)
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", str(value))
    # Leave unknown tokens visible: a missing value should be easy to spot in a
    # trace instead of silently disappearing.
    return text


def clear_prompt_cache() -> None:
    load_prompt.cache_clear()
