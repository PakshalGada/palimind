"""FlashAsk retrieval core.

Design goals:

* one embedding, one round of parallel lanes, hard deadline;
* no LLM on the retrieval critical path;
* query-focused sentence compression before prompting;
* an extractive answer when the evidence already contains the answer;
* an index-aware cache so repeat questions are effectively free.
"""

from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from palimind.ask.router import classify_query, normalize_query

logger = logging.getLogger(__name__)

_CACHE_TTL = 600.0
_CACHE_MAX = 256
_CACHE: dict[tuple, tuple[float, dict[str, Any]]] = {}
_ANSWER_CACHE: dict[tuple, tuple[float, dict[str, Any]]] = {}
_ANSWER_TTL = 600.0
_ANSWER_MAX = 128
_FINGERPRINT_TTL = 2.0
_FINGERPRINTS: dict[str, tuple[float, str]] = {}

_EMBED_POOL: ThreadPoolExecutor | None = None


def _embed_pool() -> ThreadPoolExecutor:
    """One small shared pool: unique Ask queries cannot spawn unbounded threads."""
    global _EMBED_POOL
    if _EMBED_POOL is None:
        _EMBED_POOL = ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="flash-embed"
        )
    return _EMBED_POOL


_STOPWORDS = {
    "the", "and", "for", "are", "was", "were", "with", "from", "that", "this",
    "what", "which", "when", "where", "who", "whom", "how", "why", "does",
    "did", "has", "have", "had", "into", "about", "over", "under", "between",
    "there", "their", "they", "them", "then", "than", "but", "not", "can",
    "could", "should", "would", "will", "shall", "may", "might", "must", "its",
    "it's", "you", "your", "our", "we", "us", "is", "of", "in", "on", "to",
    "a", "an", "as", "at", "by", "or", "if", "do", "be", "been", "being",
}
_WORD_RE = re.compile(r"[a-z0-9][a-z0-9._%-]*", re.IGNORECASE)
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")
_NUMBER_RE = re.compile(
    r"(?:\b\d[\d,.]*(?:\s?(?:%|percent|billion|million|thousand|bn|m|k))?\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2},?\s+\d{4}\b"
    r"|\b\d{4}-\d{2}-\d{2}\b)",
    re.IGNORECASE,
)


def _terms(text: str) -> set[str]:
    return {
        word.lower()
        for word in _WORD_RE.findall(text or "")
        if len(word) > 2 and word.lower() not in _STOPWORDS
    }


def _sentences(text: str) -> list[str]:
    """Sentences with Markdown headings removed.

    Chunk content starts with its section heading ("Data Retention\nAudit logs
    ..."). That heading is not the answer and must not leak into an extractive
    sentence, so headings are dropped line by line first.
    """
    text = (text or "").strip()
    if not text:
        return []
    text = re.sub(r"(?m)^\s*#{1,6}\s*", "", text)
    parts: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # A heading is a short unpunctuated line ("Data Retention"), not a
        # wrapped prose line that happens to lack a final period.
        if (
            len(line.split()) <= 4
            and not re.search(r"[.!?:;]\s*$", line)
            and not re.search(r"\d", line)
        ):
            continue
        parts.extend(part.strip() for part in _SENTENCE_RE.split(line) if part.strip())
    return parts or [text]


def index_fingerprint(root: Path, *, force: bool = False) -> str:
    """Cheap identity of the current index, used as a cache generation.

    Called on every Ask turn, so the identity itself is memoized briefly. Two
    seconds is short enough that a new index becomes visible, and long enough
    that repeated questions do not touch the stamp JSON or SQLite at all.
    """
    from palimind.storage.db import get_connection
    from palimind.storage.vector_store import read_stamp

    key = str(root)
    now = time.time()
    cached = _FINGERPRINTS.get(key)
    if not force and cached and now - cached[0] < _FINGERPRINT_TTL:
        return cached[1]

    stamp = read_stamp(root) or {}
    count = 0
    last = 0.0
    try:
        conn = get_connection(root)
    except Exception:  # noqa: BLE001 - missing index means a unique-ish stamp
        return f"{stamp.get('model')}:{stamp.get('dim')}:empty"
    try:
        row = conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(last_indexed), 0) FROM files"
        ).fetchone()
        count = int(row[0] or 0)
        last = float(row[1] or 0.0)
    except Exception:  # noqa: BLE001
        pass
    finally:
        conn.close()
    fingerprint = f"{stamp.get('model')}:{stamp.get('dim')}:{count}:{round(last, 3)}"
    _FINGERPRINTS[key] = (now, fingerprint)
    if len(_FINGERPRINTS) > 64:
        _FINGERPRINTS.pop(next(iter(_FINGERPRINTS)), None)
    return fingerprint


def clear_flash_cache(*, fingerprints: bool = False) -> None:
    """Drop retrieval and answer caches; fingerprints expire on a short TTL."""
    _CACHE.clear()
    _ANSWER_CACHE.clear()
    if fingerprints:
        _FINGERPRINTS.clear()


def answer_cache_get(key: tuple) -> dict[str, Any] | None:
    cached = _ANSWER_CACHE.get(key)
    if not cached:
        return None
    stored_at, payload = cached
    if time.time() - stored_at > _ANSWER_TTL:
        _ANSWER_CACHE.pop(key, None)
        return None
    return payload


def answer_cache_set(key: tuple, payload: dict[str, Any]) -> None:
    if len(_ANSWER_CACHE) >= _ANSWER_MAX:
        oldest = min(_ANSWER_CACHE.items(), key=lambda item: item[1][0])[0]
        _ANSWER_CACHE.pop(oldest, None)
    _ANSWER_CACHE[key] = (time.time(), payload)


def _fts_lane(root: Path, query: str, limit: int, conn: Any | None = None) -> list[dict]:
    from palimind.storage.db import fts_search, get_connection

    own = conn is None
    conn = conn or get_connection(root)
    try:
        # BM25 OR first: it is the useful lane for natural questions. The
        # all-terms AND query is a high-precision fallback for thin results.
        results = fts_search(conn, query, limit, mode="any")
        if len(results) < 2:
            seen = {item.get("chunk_db_id") for item in results}
            for item in fts_search(conn, query, limit, mode="all"):
                if item.get("chunk_db_id") not in seen:
                    results.append(item)
        for result in results:
            result["search_type"] = "keyword"
        return results
    except Exception as exc:  # noqa: BLE001
        logger.debug("FlashAsk FTS lane failed: %s", exc)
        return []
    finally:
        if own:
            conn.close()


def _summary_lane(root: Path, query: str, limit: int, conn: Any | None = None) -> list[dict]:
    from palimind.storage.db import get_connection, search_summary_files

    own = conn is None
    conn = conn or get_connection(root)
    try:
        hits = search_summary_files(conn, query, limit)
        return [
            {
                "file_path": hit.get("file_path") or "",
                "content": (
                    f"[Document summary: {hit.get('file_path')}]\n"
                    f"{str(hit.get('summary') or '')[:1400]}"
                ),
                "section_title": "Document Summary",
                "search_type": "summary",
                "relevance_score": 0.5,
                "doc_year": hit.get("doc_year"),
                "doc_type": hit.get("doc_type", "other"),
            }
            for hit in hits
            if hit.get("file_path")
        ]
    except Exception as exc:  # noqa: BLE001
        logger.debug("FlashAsk summary lane failed: %s", exc)
        return []
    finally:
        if own:
            conn.close()


def _embed_query(
    root: Path,
    query: str,
    ollama_url: str,
    embed_model: str,
    deadline_ms: int = 220,
) -> list[float] | None:
    from palimind.core.embedder import generate_embeddings_batch
    from palimind.storage.vector_store import index_dimension

    try:
        vectors = generate_embeddings_batch(
            [query],
            ollama_url,
            embed_model,
            root,
            expected_dim=index_dimension(root),
            timeout=max(1.0, deadline_ms / 250.0),
        )
    except Exception as exc:  # noqa: BLE001 - FTS can still answer
        logger.debug("FlashAsk embedding failed: %s", exc)
        return None
    return vectors[0] if vectors else None


def _vector_lane(root: Path, vector: list[float], limit: int) -> list[dict]:
    from palimind.storage.vector_store import search as vector_search

    try:
        results = vector_search(root, vector, limit=limit)
        for result in results:
            result["search_type"] = "semantic"
        return results
    except Exception as exc:  # noqa: BLE001
        logger.debug("FlashAsk vector lane failed: %s", exc)
        return []


def _compress_result(query: str, result: dict[str, Any], max_sentences: int = 3) -> dict:
    """Keep the sentences that answer the query; drop the rest of the section."""
    content = str(result.get("content") or "").strip()
    sentences = _sentences(content)
    if len(sentences) <= max_sentences:
        return result

    terms = _terms(query)
    wants_number = bool(_NUMBER_RE.search(query))
    scored: list[tuple[float, int, str]] = []
    for index, sentence in enumerate(sentences):
        sentence_terms = _terms(sentence)
        overlap = len(terms & sentence_terms) / max(1, len(terms))
        bonus = 0.0
        if wants_number and _NUMBER_RE.search(sentence):
            bonus += 0.8
        if index == 0:
            bonus += 0.1
        scored.append((overlap + bonus, index, sentence))

    keep = sorted(scored, key=lambda item: -item[0])[:max_sentences]
    keep.sort(key=lambda item: item[1])
    compressed = dict(result)
    text = " ".join(sentence for _, _, sentence in keep).strip()
    compressed["content"] = text
    compressed["token_estimate"] = max(1, len(text) // 4)
    compressed["compressed"] = True
    return compressed


def _best_sentence(query: str, result: dict[str, Any]) -> tuple[str, float]:
    """Best answer sentence from one result and its match score."""
    sentences = _sentences(str(result.get("content") or ""))
    if not sentences:
        return "", 0.0
    terms = _terms(query)
    wants_number = bool(_NUMBER_RE.search(query))
    quote = re.search(r'"([^"]{2,})"', query)
    quote_text = quote.group(1).lower() if quote else ""

    best = ("", 0.0)
    for sentence in sentences:
        lowered = sentence.lower()
        if quote_text and quote_text not in lowered:
            continue
        if wants_number and not _NUMBER_RE.search(sentence):
            continue
        sentence_terms = _terms(sentence)
        overlap = len(terms & sentence_terms) / max(1, len(terms))
        score = overlap
        if wants_number:
            score += 0.5
        if quote_text:
            score += 0.5
        if score > best[1]:
            best = (sentence, score)
    return best


def _extractive_answer(
    query: str,
    results: list[dict[str, Any]],
) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    for index, result in enumerate(results, start=1):
        sentence, score = _best_sentence(query, result)
        if not sentence or score <= 0:
            continue
        if best is None or score > best["score"]:
            best = {
                "sentence": sentence.strip(),
                "score": round(score, 4),
                "marker": index,
                "file": result.get("file_path") or "",
                "section": result.get("section_title") or result.get("main_section") or "",
                "page": result.get("page_number"),
            }
    return best


def _format_instant(best: dict[str, Any] | None) -> str:
    if not best:
        return ""
    where = str(best.get("file") or "")
    if best.get("section"):
        where += f" → {best['section']}"
    if best.get("page"):
        where += f" (p. {best['page']})"
    sentence = str(best["sentence"]).strip()
    if not sentence.endswith((".", "!", "?")):
        sentence += "."
    return f"{sentence} — {where} [{best['marker']}]"


def _fts_gate(
    root: Path,
    query: str,
    info: dict[str, Any],
) -> tuple[list[dict], dict[str, Any] | None, float]:
    """Try to answer a factual lookup from FTS before touching embeddings.

    Returns ``(compressed_hits, early_packet)``. The hits are reused by the
    full path so a miss does not pay for keyword search twice.
    """
    from palimind.rag.retrieve import _assemble_context

    started = time.perf_counter()
    hits = _fts_lane(root, query, max(10, int(info["limit"]) * 3))
    fts_ms = round((time.perf_counter() - started) * 1000, 1)
    if not hits:
        return [], None, fts_ms
    compress_started = time.perf_counter()
    compressed = [_compress_result(query, hit) for hit in hits]
    compress_ms = round((time.perf_counter() - compress_started) * 1000, 1)
    if info["kind"] != "lookup":
        return compressed, None, fts_ms

    best = _extractive_answer(query, compressed)
    if not best or best["score"] < 0.6 or len(str(best["sentence"])) < 15:
        return compressed, None, fts_ms

    parts, kept = _assemble_context(compressed, None)
    sources: list[str] = []
    for result in kept:
        path = str(result.get("file_path") or "")
        if path and path not in sources:
            sources.append(path)
    timings = {
        "retrieve_ms": fts_ms,
        "fts_ms": fts_ms,
        "summary_ms": 0.0,
        "embed_ms": 0.0,
        "vector_ms": 0.0,
        "compress_ms": compress_ms,
    }
    context = {
        "content": "\n\n".join(parts),
        "sources": sources,
        "results": kept,
        "total_results": len(kept),
        "errors": [],
        "timings": timings,
        "has_media": False,
    }
    return compressed, {"context": context, "best": best, "timings": timings}, fts_ms


def _select_fast(results: list[dict], limit: int, per_file_cap: int = 2) -> list[dict]:
    """Per-file diversity without the fuzzy-matching cost of full MMR."""
    selected: list[dict] = []
    counts: dict[str, int] = {}
    for result in results:
        path = str(result.get("file_path") or "")
        if per_file_cap and counts.get(path, 0) >= per_file_cap:
            continue
        counts[path] = counts.get(path, 0) + 1
        selected.append(result)
        if len(selected) >= limit:
            break
    return selected


def fast_retrieve(
    root: Path,
    query: str,
    *,
    files_filter: list[str] | None = None,
    ollama_url: str = "",
    embed_model: str = "",
    deadline_ms: int = 220,
    limit: int = 6,
    include_summary: bool = True,
    fts_results: list[dict] | None = None,
) -> dict[str, Any]:
    """Deadline-bounded retrieval: FTS + summaries + one embedding + vectors."""
    from palimind.rag.retrieve import (
        _assemble_context,
        expand_parent_sections,
        rrf_fuse,
    )
    from palimind.storage.db import get_connection

    started = time.perf_counter()
    deadline_s = max(0.05, deadline_ms / 1000.0)
    errors: list[str] = []
    timings: dict[str, float] = {}

    embed_future = _embed_pool().submit(
        _embed_query, root, query, ollama_url, embed_model, deadline_ms
    )
    conn = None
    try:
        # FTS + summary run on the main thread while the embedding request is
        # in flight. SQLite is fast here and one connection beats three lanes
        # each opening their own.
        conn = get_connection(root)
        if fts_results is not None:
            fts = list(fts_results)
            timings["fts_ms"] = 0.0
        else:
            fts_started = time.perf_counter()
            fts = _fts_lane(root, query, max(12, limit * 3), conn=conn)
            timings["fts_ms"] = round((time.perf_counter() - fts_started) * 1000, 1)
        summary_started = time.perf_counter()
        summaries = (
            _summary_lane(root, query, 6, conn=conn) if include_summary else []
        )
        timings["summary_ms"] = round((time.perf_counter() - summary_started) * 1000, 1)

        vector: list[dict] = []
        embed_started = time.perf_counter()
        remaining = max(0.02, deadline_s - (time.perf_counter() - started))
        try:
            vector_value = embed_future.result(timeout=remaining)
        except TimeoutError:
            vector_value = None
            errors.append(f"embedding lane missed the {deadline_ms}ms deadline")
        except Exception as exc:  # noqa: BLE001
            vector_value = None
            errors.append(f"embedding lane failed: {exc}")
        timings["embed_ms"] = round((time.perf_counter() - embed_started) * 1000, 1)
        if vector_value:
            vector_started = time.perf_counter()
            vector = _vector_lane(root, vector_value, max(12, limit * 3))
            timings["vector_ms"] = round((time.perf_counter() - vector_started) * 1000, 1)
        else:
            timings["vector_ms"] = 0.0

        timings["retrieve_ms"] = round((time.perf_counter() - started) * 1000, 1)

        ranked: list[list[dict]] = []
        weights: list[float] = []
        if fts:
            ranked.append(fts)
            weights.append(1.0)
        if vector:
            ranked.append(vector)
            weights.append(1.05)
        if summaries:
            ranked.append(summaries)
            weights.append(0.7)

        fused = [entry["result"] for entry in rrf_fuse(ranked, weights=weights)] if ranked else []
        if files_filter:
            fused = [
                result
                for result in fused
                if any(token in str(result.get("file_path") or "") for token in files_filter)
            ]

        selected = _select_fast(fused, max(1, limit), per_file_cap=2)
        if selected:
            # Expand only the top few; the rest can be compressed as child
            # chunks. Full parent expansion of every candidate is wasted work.
            try:
                head = expand_parent_sections(
                    conn, selected[:3], max_tokens=600, enabled=True
                )
                selected = head + selected[3:]
            except Exception as exc:  # noqa: BLE001
                errors.append(f"parent expansion failed: {exc}")

        compress_started = time.perf_counter()
        compressed = [_compress_result(query, result) for result in selected]
        parts, kept = _assemble_context(compressed, None)
        timings["compress_ms"] = round((time.perf_counter() - compress_started) * 1000, 1)
        timings["total_ms"] = round((time.perf_counter() - started) * 1000, 1)
        sources: list[str] = []
        for result in kept:
            path = str(result.get("file_path") or "")
            if path and path not in sources:
                sources.append(path)
        return {
            "content": "\n\n".join(parts),
            "sources": sources,
            "results": kept,
            "total_results": len(kept),
            "errors": errors,
            "timings": timings,
            "has_media": any(r.get("media_start_ts") is not None for r in kept),
        }
    finally:
        if conn is not None:
            conn.close()


def fast_ask(
    root: Path,
    query: str,
    *,
    files_filter: list[str] | None = None,
    ollama_url: str = "",
    embed_model: str = "",
    deadline_ms: int = 220,
) -> dict[str, Any]:
    """Classify → retrieve → compress → optionally answer extractively."""
    root = Path(root)
    info = classify_query(query)
    fingerprint = index_fingerprint(root)
    key = (
        str(root),
        fingerprint,
        normalize_query(query),
        tuple(sorted(files_filter or [])),
        int(info["limit"]),
        int(deadline_ms),
    )
    now = time.time()
    cached = _CACHE.get(key)
    if cached and now - cached[0] < _CACHE_TTL:
        packet = dict(cached[1])
        packet["cached"] = True
        packet["timings"] = {**packet.get("timings", {}), "retrieve_ms": 0.1}
        return packet

    gate_hits, early, gate_ms = _fts_gate(root, query, info)
    if early:
        context = early["context"]
        best = early["best"]
        instant = {
            "text": _format_instant(best),
            "marker": best["marker"],
            "score": best["score"],
            "sentence": best["sentence"],
        }
        confidence = min(
            0.98,
            0.55
            + 0.35 * float(best.get("score") or 0.0)
            + (0.05 if len(context.get("sources") or []) > 1 else 0.0),
        )
        packet = {
            "query": query,
            "kind": info["kind"],
            "signals": info["signals"],
            "context_tokens": info["context_tokens"],
            "output_tokens": info["output_tokens"],
            "context": context,
            "instant": instant,
            "confidence": round(confidence, 3),
            "fingerprint": fingerprint,
            "cached": False,
            "early_exit": True,
            "timings": context.get("timings") or {},
        }
        if len(_CACHE) >= _CACHE_MAX:
            oldest = min(_CACHE.items(), key=lambda item: item[1][0])[0]
            _CACHE.pop(oldest, None)
        _CACHE[key] = (now, packet)
        return packet

    context = fast_retrieve(
        root,
        query,
        files_filter=files_filter,
        ollama_url=ollama_url,
        embed_model=embed_model,
        deadline_ms=deadline_ms,
        # Lookups always over-fetch a few candidates: the answer often sits in
        # a lower-ranked section of a matching file. The model still receives
        # only the compressed top passages.
        limit=max(6, int(info["limit"])),
        include_summary=info["kind"] != "lookup",
        fts_results=gate_hits,
    )
    context["timings"]["fts_ms"] = gate_ms
    context["timings"]["retrieve_ms"] = round(
        float(context["timings"].get("retrieve_ms") or 0.0) + gate_ms, 1
    )
    results = context.get("results") or []
    instant = None
    if info["kind"] == "lookup":
        best = _extractive_answer(query, results)
        if best and best["score"] >= 0.45:
            instant = {
                "text": _format_instant(best),
                "marker": best["marker"],
                "score": best["score"],
                "sentence": best["sentence"],
            }

    coverage = 0.0
    if results:
        top_terms = _terms(str(results[0].get("content") or ""))
        query_terms = _terms(query)
        coverage = len(query_terms & top_terms) / max(1, len(query_terms))
    confidence = min(
        1.0,
        0.45 * coverage
        + (0.4 if instant else 0.0)
        + (0.15 if len(context.get("sources") or []) > 1 else 0.0),
    )
    packet = {
        "query": query,
        "kind": info["kind"],
        "signals": info["signals"],
        "context_tokens": info["context_tokens"],
        "output_tokens": info["output_tokens"],
        "context": context,
        "instant": instant,
        "confidence": round(confidence, 3),
        "fingerprint": fingerprint,
        "cached": False,
        "early_exit": False,
        "timings": context.get("timings") or {},
    }
    if len(_CACHE) >= _CACHE_MAX:
        oldest = min(_CACHE.items(), key=lambda item: item[1][0])[0]
        _CACHE.pop(oldest, None)
    _CACHE[key] = (now, packet)
    return packet
