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

# Bumping either version invalidates the in-process packet and answer caches.
# Keep them in one place so a prompt or retrieval change cannot leave an old
# packet behind.
_CACHE_VERSION = 2
_PROMPT_VERSION = "flashask-2026-12-02"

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
_PHRASE_RE = re.compile(r'"([^"]{2,})"')
_RECENCY_RE = re.compile(
    r"\b(latest|recent|recently|current|currently|newest|up[- ]to[- ]date|today)\b",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(
    r"(?:\b\d[\d,.]*(?:\s?(?:%|percent|billion|million|thousand|bn|m|k))?\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2},?\s+\d{4}\b"
    r"|\b\d{4}-\d{2}-\d{2}\b)",
    re.IGNORECASE,
)


def _fts_query_terms(query: str) -> list[str]:
    """FTS terms without stopwords, keeping short values and numbers.

    ``_terms`` intentionally drops tokens shorter than three characters for
    semantic coverage. Keyword search cannot afford that: ``AI``, ``Q3``,
    ``10-K`` and ``2023`` are often the most discriminating part of a query.
    Quoted phrases are handled separately so their words do not leak into the
    OR lane.
    """
    text = _PHRASE_RE.sub(" ", query or "")
    terms: list[str] = []
    seen: set[str] = set()
    for raw in _WORD_RE.findall(text):
        token = raw.strip("._%-").lower()
        if not token or token in _STOPWORDS:
            continue
        if len(token) < 2 and not token.isdigit():
            continue
        if token in seen:
            continue
        seen.add(token)
        terms.append(token)
    return terms


def _fts_phrase_queries(query: str) -> list[str]:
    """FTS5 phrase expressions for quoted spans in the question."""
    phrases: list[str] = []
    for raw in _PHRASE_RE.findall(query or ""):
        tokens = [token.lower() for token in _WORD_RE.findall(raw)]
        if len(tokens) < 2:
            continue
        phrase = " ".join(tokens).replace('"', '""')
        phrases.append(f'"{phrase}"')
    return phrases


def _terms(text: str) -> set[str]:
    terms: set[str] = set()
    for word in _WORD_RE.findall(text or ""):
        token = word.lower().strip("._%-")
        if len(token) > 2 and token not in _STOPWORDS:
            terms.add(token)
    return terms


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


def _looks_like_heading(sentence: str) -> bool:
    """Cheap signal for a title-like line that is not an answer sentence."""
    text = (sentence or "").strip()
    if not text or re.search(r"[.!?]\s*$", text):
        return False
    words = text.split()
    if len(words) > 6:
        return False
    letters = [word for word in words if any(char.isalpha() for char in word)]
    if not letters:
        return False
    capitalized = sum(1 for word in letters if word[0].isupper())
    return capitalized >= max(1, (len(letters) + 1) // 2)


def _sentence_term_weights(
    terms: set[str], sentence_terms: list[set[str]]
) -> dict[str, float]:
    """Weight query terms by length and rarity within one chunk.

    No corpus-wide IDF pass is needed: long terms are usually more specific,
    and a term repeated across many sentences in the same chunk is less useful
    for picking the one sentence that answers the question.
    """
    if not terms:
        return {}
    document_frequency = dict.fromkeys(terms, 0)
    for sentence in sentence_terms:
        for term in terms & sentence:
            document_frequency[term] += 1
    return {
        term: (1.0 + 0.12 * max(0, len(term) - 3))
        / (1.0 + 0.4 * max(0, document_frequency[term] - 1))
        for term in terms
    }


def _matched_weight(weights: dict[str, float], sentence_terms: set[str]) -> float:
    total = sum(weights.values())
    if total <= 0:
        return 0.0
    matched = sum(weight for term, weight in weights.items() if term in sentence_terms)
    return matched / total


def _query_numbers(query: str) -> set[str]:
    return {value.lower().strip() for value in _NUMBER_RE.findall(query or "") if value.strip()}


def _count_files(conn: Any) -> int:
    try:
        row = conn.execute("SELECT COUNT(*) FROM files").fetchone()
        return int(row[0] or 0)
    except Exception:  # noqa: BLE001 - coverage is best-effort
        return 0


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
    from palimind.storage.db import (
        fts_phrase_search,
        fts_search,
        get_connection,
    )

    own = conn is None
    conn = conn or get_connection(root)
    try:
        results: list[dict] = []
        seen: set[Any] = set()

        def _add(items: list[dict]) -> None:
            for item in items:
                chunk_id = item.get("chunk_db_id")
                if chunk_id in seen:
                    continue
                seen.add(chunk_id)
                results.append(item)

        # Exact quoted spans are high precision and cheap: run them first so
        # a phrase hit outranks the noisy OR-of-prefixes lane.
        for phrase_query in _fts_phrase_queries(query)[:2]:
            _add(fts_phrase_search(conn, phrase_query, limit))

        # BM25 OR next: it is the useful lane for natural questions. The
        # all-terms AND query is a high-precision fallback for thin results.
        # Normalized terms keep Q3/2023/AI/10-K while dropping stopwords.
        normalized = " ".join(_fts_query_terms(query)) or query
        _add(fts_search(conn, normalized, limit, mode="any"))
        if len(results) < 2:
            _add(fts_search(conn, normalized, limit, mode="all"))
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
    sentence_terms = [_terms(sentence) for sentence in sentences]
    weights = _sentence_term_weights(terms, sentence_terms)
    wants_number = bool(_NUMBER_RE.search(query))
    query_numbers = _query_numbers(query)
    scored: list[tuple[float, int, str]] = []
    for index, (sentence, matches) in enumerate(zip(sentences, sentence_terms, strict=False)):
        score = _matched_weight(weights, matches)
        if wants_number and _NUMBER_RE.search(sentence):
            score += 0.8
        if query_numbers:
            lowered = sentence.lower()
            if any(number in lowered for number in query_numbers):
                score += 0.3
        if _looks_like_heading(sentence):
            score -= 0.6
        if index == 0:
            score += 0.1
        scored.append((score, index, sentence))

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
    sentence_terms = [_terms(sentence) for sentence in sentences]
    weights = _sentence_term_weights(terms, sentence_terms)
    wants_number = bool(_NUMBER_RE.search(query))
    query_numbers = _query_numbers(query)
    quote = _PHRASE_RE.search(query)
    quote_text = quote.group(1).lower() if quote else ""

    best = ("", 0.0)
    for sentence, matches in zip(sentences, sentence_terms, strict=False):
        lowered = sentence.lower()
        if quote_text and quote_text not in lowered:
            continue
        if wants_number and not _NUMBER_RE.search(sentence):
            continue
        score = _matched_weight(weights, matches)
        if wants_number:
            score += 0.5
        if query_numbers and any(number in lowered for number in query_numbers):
            score += 0.3
        if quote_text:
            score += 0.5
        if _looks_like_heading(sentence):
            score -= 0.4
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
    *,
    answer_query: str | None = None,
) -> tuple[list[dict], dict[str, Any] | None, float, int]:
    """Try to answer a factual lookup from FTS before touching embeddings.

    Returns ``(compressed_hits, early_packet, fts_ms, total_files)``. The hits
    are reused by the full path so a miss does not pay for keyword search
    twice, and the file count shares the lane's connection.
    """
    from palimind.rag.retrieve import _assemble_context
    from palimind.storage.db import get_connection

    started = time.perf_counter()
    conn = get_connection(root)
    try:
        total_files = _count_files(conn)
        hits = _fts_lane(root, query, max(10, int(info["limit"]) * 3), conn=conn)
    finally:
        conn.close()
    fts_ms = round((time.perf_counter() - started) * 1000, 1)
    if not hits:
        return [], None, fts_ms, total_files
    answer = answer_query or query
    compress_started = time.perf_counter()
    compressed = [_compress_result(answer, hit) for hit in hits]
    compress_ms = round((time.perf_counter() - compress_started) * 1000, 1)
    if info["kind"] != "lookup":
        return compressed, None, fts_ms, total_files

    best = _extractive_answer(answer, compressed)
    if not best or best["score"] < 0.6 or len(str(best["sentence"])) < 15:
        return compressed, None, fts_ms, total_files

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
        "consulted": len(sources),
        "total_files": total_files,
        "errors": [],
        "timings": timings,
        "has_media": False,
    }
    return compressed, {"context": context, "best": best, "timings": timings}, fts_ms, total_files


def _result_year(result: dict[str, Any]) -> int:
    try:
        return int(result.get("doc_year") or 0)
    except (TypeError, ValueError):
        return 0


def _rerank_results(query: str, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Cheap deterministic rerank over already-fused candidates.

    No database access and no embeddings: only metadata and the candidate text
    are inspected. The fused score stays the base; lexical and recency signals
    adjust it multiplicatively so the original ranking is never discarded.
    """
    if not results:
        return results

    terms = set(_fts_query_terms(query))
    numbers = _query_numbers(query)
    phrases = [match.group(1).lower() for match in _PHRASE_RE.finditer(query or "")]
    wants_recency = bool(_RECENCY_RE.search(query or ""))
    years = [_result_year(result) for result in results]
    known_years = [year for year in years if year > 0]
    min_year = min(known_years) if known_years else 0
    max_year = max(known_years) if known_years else 0

    scored: list[tuple[float, int, dict[str, Any]]] = []
    for index, result in enumerate(results):
        path = str(result.get("file_path") or "")
        basename = Path(path).name.lower()
        section = " ".join(
            str(result.get(key) or "")
            for key in ("section_title", "main_section", "subsection", "parent_section")
        ).lower()
        content = str(result.get("content") or "")

        boost = 0.0
        if terms:
            path_hits = sum(1 for term in terms if term in basename)
            section_hits = sum(1 for term in terms if term in section)
            boost += 0.45 * min(path_hits, 3) + 0.3 * min(section_hits, 3)
        if numbers:
            content_lowered = content.lower()
            number_hits = sum(1 for number in numbers if number in content_lowered)
            if number_hits:
                boost += 0.45 * number_hits / len(numbers)
        if phrases:
            content_lowered = content.lower()
            if any(phrase in content_lowered for phrase in phrases):
                boost += 0.4
        if wants_recency and years[index] > 0 and max_year > min_year:
            boost += 0.35 * (years[index] - min_year) / (max_year - min_year)

        base = float(result.get("rrf_score") or result.get("relevance_score") or 0.0) or 0.01
        scored.append((base * (1.0 + min(boost, 1.5)), index, result))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [result for _, _, result in scored]


def _select_fast(
    results: list[dict],
    limit: int,
    per_file_cap: int = 2,
    per_section_cap: int = 2,
) -> list[dict]:
    """Per-file and per-section diversity without the cost of full MMR."""
    selected: list[dict] = []
    file_counts: dict[str, int] = {}
    section_counts: dict[tuple[str, str], int] = {}
    for result in results:
        path = str(result.get("file_path") or "")
        if per_file_cap and file_counts.get(path, 0) >= per_file_cap:
            continue
        section = str(
            result.get("section_title") or result.get("main_section") or ""
        ).strip().lower()
        section_key = (path, section)
        if per_section_cap and section_counts.get(section_key, 0) >= per_section_cap:
            continue
        file_counts[path] = file_counts.get(path, 0) + 1
        section_counts[section_key] = section_counts.get(section_key, 0) + 1
        selected.append(result)
        if len(selected) >= limit:
            break
    return selected


_ANAPHORA_RE = re.compile(
    r"\b(it|its|they|them|their|that|this|those|these|he|she|his|her|there)\b",
    re.IGNORECASE,
)
_FOLLOWUP_RE = re.compile(
    r"^(and|also|so|then|what about|how about|what else|anything else|why)\b",
    re.IGNORECASE,
)


def followup_search_query(query: str, history: list[dict] | None) -> str:
    """Expand a short anaphoric follow-up with the previous user turn.

    "What about 2024?" has almost no retrievable terms on its own. Prefixing the
    previous question costs nothing (the same single embedding) and keeps the
    fast path from losing the subject of the conversation.
    """
    text = (query or "").strip()
    if not text or not history or len(text.split()) > 8:
        return text
    previous = ""
    for item in reversed(history):
        if str(item.get("role") or "") != "user":
            continue
        previous = str(item.get("content") or "").strip()
        if previous:
            break
    if not previous or previous == text:
        return text
    if not (_ANAPHORA_RE.search(text) or _FOLLOWUP_RE.search(text)):
        return text
    return f"{previous[:320]} {text}"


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
    total_files: int | None = None,
    search_query: str | None = None,
) -> dict[str, Any]:
    """Deadline-bounded retrieval: FTS + summaries + one embedding + vectors."""
    from palimind.rag.retrieve import (
        _assemble_context,
        _enrich_provenance,
        expand_parent_sections,
        rrf_fuse,
    )
    from palimind.storage.db import get_connection

    started = time.perf_counter()
    deadline_s = max(0.05, deadline_ms / 1000.0)
    errors: list[str] = []
    timings: dict[str, float] = {}
    # Lanes search the expanded query; sentence compression and the extractive
    # answer below still use the user's literal question.
    lane_query = (search_query or query).strip() or query

    embed_future = _embed_pool().submit(
        _embed_query, root, lane_query, ollama_url, embed_model, deadline_ms
    )
    conn = None
    try:
        # FTS + summary run on the main thread while the embedding request is
        # in flight. SQLite is fast here and one connection beats three lanes
        # each opening their own.
        conn = get_connection(root)
        if total_files is None:
            total_files = _count_files(conn)
        if fts_results is not None:
            fts = list(fts_results)
            timings["fts_ms"] = 0.0
        else:
            fts_started = time.perf_counter()
            fts = _fts_lane(root, lane_query, max(12, limit * 3), conn=conn)
            timings["fts_ms"] = round((time.perf_counter() - fts_started) * 1000, 1)
        summary_started = time.perf_counter()
        summaries = (
            _summary_lane(root, lane_query, 6, conn=conn) if include_summary else []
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
        fused = _rerank_results(query, fused)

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

        # Saved-source metadata (source_id, URL, title) lets Ask render a
        # clickable source and improves citation labels. One lookup by path.
        _enrich_provenance(root, selected)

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
            "consulted": len(sources),
            "total_files": total_files,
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
    search_query: str | None = None,
) -> dict[str, Any]:
    """Classify → retrieve → compress → optionally answer extractively."""
    root = Path(root)
    info = classify_query(query)
    fingerprint = index_fingerprint(root)
    lane_query = (search_query or query).strip() or query
    key = (
        _CACHE_VERSION,
        _PROMPT_VERSION,
        str(root),
        fingerprint,
        normalize_query(query),
        normalize_query(lane_query),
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

    gate_hits, early, gate_ms, total_files = _fts_gate(
        root, lane_query, info, answer_query=query
    )
    instant: dict[str, Any] | None = None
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
        total_files=total_files,
        search_query=lane_query,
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
