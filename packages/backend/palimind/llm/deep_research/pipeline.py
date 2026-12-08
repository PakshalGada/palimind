"""Deep Research entry point.

The implementation lives in :mod:`palimind.research.pipeline`. This module
keeps the historical ``run_deep_research_pipeline`` signature and the two
small helpers used by callers/tests, so the SSE stream, plan-review modal and
research project store do not need to change.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from palimind.llm.mixture_of_expert.agents import run_agent
from palimind.llm.mixture_of_expert.llm import llm_chat_safe
from palimind.settings import DR_VERIFY


async def run_deep_research_pipeline(
    user_query: str,
    ollama_url: str,
    orchestrator_model: str,
    worker_model: str,
    num_subtopics: int = 5,
    on_progress: Callable[[dict], Awaitable[None]] | None = None,
    short_term: list[dict] | None = None,
    mid_term_summary: str | None = None,
    long_term_episodes: list[dict] | None = None,
    root: Path | None = None,
    worker_url: str | None = None,
    on_plan: Callable[[list[dict]], Awaitable[list[dict] | None]] | None = None,
    on_clarify: Callable[[str], Awaitable[str | None]] | None = None,
) -> dict[str, Any]:
    """Clarifier -> lead planner -> structured subagents -> gap rounds ->
    writer -> claim verifier. Returns the legacy result shape."""
    from palimind.research.pipeline import PipelineConfig, run_research_pipeline

    config = PipelineConfig.from_settings(num_subtopics=num_subtopics)
    # Keep the module-level DR_VERIFY switch for compatibility with callers
    # and tests; settings supplies the default.
    config.enable_verifier = bool(DR_VERIFY) and config.enable_verifier
    return await run_research_pipeline(
        user_query,
        ollama_url=ollama_url,
        orchestrator_model=orchestrator_model,
        worker_model=worker_model,
        num_subtopics=num_subtopics,
        on_progress=on_progress,
        on_plan=on_plan,
        llm_fn=llm_chat_safe,
        run_agent_fn=run_agent,
        root=root,
        worker_url=worker_url,
        short_term=short_term,
        mid_term_summary=mid_term_summary,
        long_term_episodes=long_term_episodes,
        config=config,
        on_clarify=on_clarify,
    )


def _needs_refinement(critique: dict[str, Any]) -> bool:
    if not critique or not isinstance(critique, dict):
        return False
    if critique.get("answers_query") is False:
        return True
    for key in ("missing_scope", "missing_facts", "conflicts"):
        if str(critique.get(key) or "").strip():
            return True
    return False


def _format_verify_feedback(critique: dict[str, Any]) -> str:
    lines = []
    for key, label in (
        ("missing_scope", "Did not fully answer the query"),
        ("missing_facts", "Missing important facts"),
        ("conflicts", "Conflicting or unsupported claims"),
        ("structure", "Structure issues"),
        ("suggestions", "Suggestions"),
    ):
        value = str(critique.get(key) or "").strip()
        if value:
            lines.append(f"- {label}: {value}")
    return (
        "\n".join(lines)
        if lines
        else "Reviewer found no specific issues; make the report more precise."
    )
