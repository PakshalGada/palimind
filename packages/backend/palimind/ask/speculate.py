"""Speculative deep retrieval for FlashAsk.

The fast answer starts immediately. A deeper retrieval (graph, MMR, more
candidates, parent expansion) runs alongside it; if it produces materially
better evidence before the first token is shown, the fast generation is
discarded and restarted with the richer context. No tokens are ever replaced
mid-stream.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from palimind.ask.flash import _NUMBER_RE, _compress_result, _terms
from palimind.rag.retrieve import _assemble_context


def should_speculate(packet: dict[str, Any]) -> bool:
    """Only spend the extra retrieval when the fast evidence is weak."""
    if packet.get("instant") is not None:
        return False
    kind = str(packet.get("kind") or "")
    if kind not in ("explain", "compare"):
        return False
    if kind == "compare":
        return True
    try:
        return float(packet.get("confidence") or 0.0) < 0.5
    except (TypeError, ValueError):
        return False


def evidence_score(context: dict[str, Any], query: str) -> float:
    """Quality proxy: source breadth, term coverage, exact values."""
    results = list(context.get("results") or [])
    if not results:
        return 0.0
    sources = {
        str(result.get("file_path") or "") for result in results if result.get("file_path")
    }
    text = " ".join(str(result.get("content") or "") for result in results)[:20_000]
    terms = _terms(query)
    coverage = len(terms & _terms(text)) / max(1, len(terms))
    exact = 0.0
    if _NUMBER_RE.search(query):
        # The query asks for a value; reward evidence that actually has one.
        query_numbers = set(_NUMBER_RE.findall(query))
        evidence_numbers = set(_NUMBER_RE.findall(text))
        exact = 1.0 if query_numbers & evidence_numbers else 0.0
    top = 0.0
    try:
        top = max(float(result.get("rrf_score") or result.get("relevance_score") or 0) for result in results)
    except (TypeError, ValueError):
        top = 0.0
    return 0.5 * len(results) + 1.5 * len(sources) + 2.0 * coverage + 1.5 * exact + 0.2 * top


def is_materially_better(
    fast: dict[str, Any],
    deep: dict[str, Any],
    query: str,
) -> bool:
    """Deep must add real evidence, not just more of the same chunks."""
    if not deep.get("results"):
        return False
    fast_sources = {
        str(result.get("file_path") or "") for result in fast.get("results") or []
    }
    deep_sources = {
        str(result.get("file_path") or "") for result in deep.get("results") or []
    }
    source_gain = len(deep_sources) - len(fast_sources)
    if source_gain < 0:
        return False
    fast_text = " ".join(str(r.get("content") or "") for r in fast.get("results") or [])
    deep_text = " ".join(str(r.get("content") or "") for r in deep.get("results") or [])
    terms = _terms(query)
    coverage_gain = 0.0
    if terms:
        fast_cov = len(terms & _terms(fast_text)) / len(terms)
        deep_cov = len(terms & _terms(deep_text)) / len(terms)
        coverage_gain = deep_cov - fast_cov
        if coverage_gain < -0.05:
            return False
    # New files are a clear win; the same files with materially better
    # coverage (more answering passages) also justify a restart.
    if source_gain == 0 and coverage_gain < 0.15:
        return False
    fast_score = evidence_score(fast, query)
    deep_score = evidence_score(deep, query)
    return deep_score >= fast_score * 1.15 and deep_score - fast_score >= 0.8


def deep_context(
    root: Path,
    query: str,
    *,
    ollama_url: str = "",
    chat_model: str = "",
    history: list[dict] | None = None,
    files_filter: list[str] | None = None,
    limit: int = 16,
) -> dict[str, Any]:
    """Agentic retrieval with a heuristic planner (no extra model call).

    Plan → parallel sub-queries → merge → more candidates than the fast lane.
    Keeping ``planner_model`` empty means the planner and sufficiency checks are
    deterministic, so the deep pass never competes with the answer model.
    """
    try:
        from palimind.document.agentic import agentic_retrieve
        from palimind.document.engine import DocumentEngine
        from palimind.rag.retrieve import _assemble_context

        engine = DocumentEngine(root, ollama_url, chat_model)
        direct = engine.retrieve_context(
            query,
            limit=max(12, limit),
            history=list(history or [])[-2:],
            files_filter=files_filter,
        )
        agentic = agentic_retrieve(
            engine,
            query,
            limit=max(8, limit),
            files_filter=files_filter,
            max_rounds=1,
            planner_model="",
        )

        merged: list[dict] = []
        seen: set[tuple[str, str, str]] = set()
        sources: list[str] = []
        for result in [*(direct.get("results") or []), *(agentic.get("results") or [])]:
            file_path = str(result.get("file_path") or "")
            section = str(result.get("section_title") or result.get("main_section") or "")
            key = (file_path, section, str(result.get("content") or "")[:120])
            if not file_path or key in seen:
                continue
            seen.add(key)
            merged.append(result)
            if file_path not in sources:
                sources.append(file_path)
        parts, kept = _assemble_context(merged, None)
        return {
            "content": "\n\n".join(parts),
            "sources": sources,
            "results": kept,
            "total_results": len(kept),
            "errors": [*(direct.get("errors") or []), *(agentic.get("errors") or [])],
            "has_media": any(r.get("media_start_ts") is not None for r in kept),
        }
    except Exception:  # noqa: BLE001 - speculation is best-effort
        return {}


def compress_context(
    context: dict[str, Any],
    query: str,
    *,
    token_budget: int | None,
) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Compress a deep context for prompting, keeping citation order."""
    compressed = [_compress_result(query, result) for result in context.get("results") or []]
    parts, kept = _assemble_context(compressed, token_budget)
    sources: list[str] = []
    for result in kept:
        path = str(result.get("file_path") or "")
        if path and path not in sources:
            sources.append(path)
    return "\n\n".join(parts), kept, sources
