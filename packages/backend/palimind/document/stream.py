from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from fastapi.responses import StreamingResponse

from palimind.config import load_config
from palimind.memory.session_store import (
    append_message_to_session,
    background_update_memory,
)


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def _reasoning(text: str) -> str:
    return _sse({"type": "reasoning", "text": text})


def _media_refs(results: list[dict]) -> list[dict]:
    refs: list[dict] = []
    seen: set[str] = set()
    for r in results:
        start_ts = r.get("media_start_ts")
        if start_ts is None:
            continue
        fp = r.get("file_path", "")
        key = f"{fp}:{round(float(start_ts), 1)}"
        if key in seen:
            continue
        seen.add(key)
        refs.append(
            {
                "file": fp,
                "start": float(start_ts),
                "end": float(r["media_end_ts"]) if r.get("media_end_ts") is not None else None,
                "snippet": (r.get("content", "") or "")[:160],
            }
        )
    return refs


_WORD_RE = re.compile(r"[a-z0-9]{3,}")


def _fallback_context(
    root: Path,
    query: str,
    files_filter: list[str] | None = None,
    limit: int = 6,
) -> dict[str, Any] | None:
    """Build context without the vector lane.

    Used when hybrid retrieval returns nothing: the space's summary FTS, then
    filename/summary overlap, then raw chunk excerpts. Ask must still answer
    from the documents (or say it cannot) rather than fall back to the model's
    general knowledge.
    """
    from palimind import knowledge
    from palimind.storage.db import get_connection, get_rich_chunks_for_file, search_summary_files

    root = Path(root)
    allowed = set(files_filter or [])
    picked: list[dict[str, Any]] = []
    try:
        conn = get_connection(root)
    except Exception:  # noqa: BLE001 - no index means no fallback
        return None
    try:
        try:
            picked = search_summary_files(conn, query, limit)
        except Exception:  # noqa: BLE001
            picked = []

        if not picked:
            listing = knowledge.list_files(root, limit=300)
            terms = set(_WORD_RE.findall((query or "").lower()))
            scored: list[tuple[int, dict[str, Any]]] = []
            for item in listing.get("files") or []:
                path = str(item.get("path") or "")
                if not path or (allowed and path not in allowed):
                    continue
                hay = f"{path} {item.get('summary') or ''}".lower()
                overlap = len(terms & set(_WORD_RE.findall(hay)))
                if overlap:
                    scored.append((overlap, item))
            scored.sort(
                key=lambda pair: (
                    -pair[0],
                    -(pair[1].get("last_indexed") or 0),
                )
            )
            picked = [
                {"file_path": item["path"], "summary": item.get("summary") or ""}
                for _, item in scored[:limit]
            ]

        if not picked:
            listing = knowledge.list_files(root, limit=100)
            picked = [
                {"file_path": item["path"], "summary": item.get("summary") or ""}
                for item in listing.get("files") or []
                if item.get("has_summary") and (not allowed or item["path"] in allowed)
            ][:limit]

        parts: list[str] = []
        sources: list[str] = []
        results: list[dict[str, Any]] = []
        for item in picked[:limit]:
            path = str(item.get("file_path") or "")
            if not path or (allowed and path not in allowed):
                continue
            summary = str(item.get("summary") or "").strip()
            text = summary
            section = "Document Summary"
            if not text:
                rows = get_rich_chunks_for_file(conn, path)
                text = "\n\n".join(
                    str(row.get("content") or "") for row in rows[:6]
                ).strip()[:3_000]
                section = "Excerpt"
            if not text:
                continue
            parts.append(f"--- Document: {path} → {section} ---\n{text}")
            sources.append(path)
            results.append(
                {
                    "file_path": path,
                    "section_title": section,
                    "page_number": None,
                    "content": text,
                    "chunk_db_id": None,
                }
            )
    finally:
        conn.close()

    if not parts:
        return None
    return {
        "content": "\n\n".join(parts),
        "sources": sources,
        "results": results,
        "total_results": len(results),
        "has_media": False,
        "errors": [],
    }


def _text_refs(results: list[dict]) -> list[dict]:
    refs: list[dict] = []
    seen: set[str] = set()
    for r in results:
        if r.get("media_start_ts") is not None:
            continue
        fp = r.get("file_path", "")
        cid = r.get("chunk_db_id")
        key = f"{fp}:{cid}"
        if key in seen:
            continue
        seen.add(key)
        refs.append(
            {
                "file": fp,
                "section": r.get("section_title") or r.get("main_section") or "",
                "page": r.get("page_number"),
                "snippet": (r.get("content", "") or "")[:160],
                "chunk_id": cid,
                "source_id": r.get("source_id") or "",
                "url": r.get("source_url") or "",
                "title": r.get("source_title") or "",
                "site": r.get("source_site") or "",
                "fetched_at": r.get("source_fetched_at"),
            }
        )
    return refs


async def _answer_stream(
    *,
    engine: Any,
    q: str,
    visible_query: str,
    context: dict[str, Any],
    active_sess_id: str | None,
    active_field: Path,
    history_to_send: list[dict] | None,
    mid_term_summary: str | None,
    long_term_episodes: list[dict] | None,
    system_prompt: str | None,
    image_paths: list[str] | None,
    attachment_context: str,
):
    """Emit citations, then stream a cited answer and persist the turn."""
    if attachment_context:
        context["content"] = (
            str(context.get("content") or "").rstrip() + "\n\n" + attachment_context
        ).strip()
        sources_list = context.setdefault("sources", [])
        if "attachment" not in sources_list:
            sources_list.append("attachment")
        yield _reasoning("Including attached document context")

    sources = context.get("sources", [])
    total = context.get("total_results", 0)
    errors = context.get("errors", [])

    media_refs = _media_refs(context.get("results", []))
    if media_refs:
        yield _sse({"type": "media_citations", "citations": media_refs})

    text_refs = _text_refs(context.get("results", []))
    if text_refs:
        yield _sse({"type": "citations", "citations": text_refs})

    for err in errors:
        yield _reasoning(f"[debug] {err}")

    if sources:
        source_list = "\n".join(f"  [{s}]" for s in sources[:8])
        yield _reasoning(
            f"Found {total} relevant passages from {len(sources)} source(s):\n{source_list}"
        )
    elif errors:
        yield _reasoning("No indexed documents found — run Sync Active Field first.")
    else:
        yield _reasoning("No matching documents found for this query.")

    yield _reasoning("Generating answer from document context with source citations...")
    if image_paths:
        yield _reasoning(f"Using {len(image_paths)} attached image(s)")

    full_text = ""
    final_text = ""
    citation_payload: dict | None = None
    reasoning_parts: list[str] = []

    def on_reasoning(chunk: str) -> None:
        reasoning_parts.append(chunk)

    try:
        stream = engine.stream_answer(
            q,
            context,
            system_prompt=system_prompt,
            history=history_to_send,
            mid_term_summary=mid_term_summary,
            long_term_episodes=long_term_episodes,
            on_reasoning=on_reasoning,
            image_paths=image_paths,
        )
        from palimind.generative.responder import aiter_stream

        # The frontend appends every ``thinking`` event, so only send the
        # reasoning that has not been sent yet (and flush any trailing
        # reasoning when the model produced no answer tokens after it).
        thinking_sent = 0

        def pending_thinking() -> str | None:
            nonlocal thinking_sent
            if len(reasoning_parts) <= thinking_sent:
                return None
            upto = len(reasoning_parts)
            text = "".join(reasoning_parts[thinking_sent:upto])
            thinking_sent = upto
            return _sse({"type": "thinking", "text": text})

        async for token in aiter_stream(stream):
            if (sse := pending_thinking()) is not None:
                yield sse
            full_text += token
            yield _sse({"type": "token", "text": token})
        if (sse := pending_thinking()) is not None:
            yield sse
    except Exception as e:
        err_msg = f"Generation error: {str(e)}"
        if not full_text:
            full_text = f"**Error:** {err_msg}"
        yield _sse({"type": "error", "text": err_msg})
    else:
        # ── Citation pass ─────────────────────────────────────────────────
        try:
            from palimind.generative.citation import (
                Source,
                finalize_citations,
                sources_from_text_refs,
            )

            citation_sources = sources_from_text_refs(text_refs)
            if not citation_sources and sources:
                citation_sources = [
                    Source(
                        marker=i + 1,
                        title=str(s).split("/")[-1],
                        kind="document",
                        file=str(s),
                    )
                    for i, s in enumerate(sources)
                ]
            if citation_sources and full_text.strip():
                result = finalize_citations(full_text, citation_sources)
                final_text = result.text
                citation_payload = result.to_dict()
                yield _sse({"type": "citation_map", **citation_payload})
                if final_text != full_text:
                    yield _sse({"type": "answer_final", "text": final_text})
        except Exception as e:
            print(f"Citation attachment failed: {e}")
    finally:
        persisted = final_text or full_text
        if active_sess_id and persisted:
            await asyncio.to_thread(
                append_message_to_session,
                active_field,
                active_sess_id,
                "system",
                persisted,
                sources=sources if sources else None,
                citations=citation_payload,
            )
            asyncio.create_task(
                background_update_memory(active_field, active_sess_id, visible_query, persisted)
            )

    yield _sse({"type": "done"})


async def document_mode_stream(
    q: str,
    active_sess_id: str | None,
    history_to_send: list[dict] | None,
    mid_term_summary: str | None,
    files_filter: list[str] | None,
    ollama_url: str,
    chat_model: str,
    active_field: Path,
    web_search: str,
    long_term_episodes: list[dict] | None = None,
    persona: str = "",
    rerank: bool | None = None,
    image_paths: list[str] | None = None,
    attachment_context: str = "",
    display_text: str | None = None,
    rag_mode: str | None = None,
    attachments: list[dict] | None = None,
) -> StreamingResponse:
    """STRICT DOCUMENT RAG MODE: answers only from indexed documents.

    ``rag_mode`` selects the retrieval strategy:
    * ``auto``   — agentic only for complex/multi-hop questions (default),
    * ``off``    — the fast single-shot hybrid pipeline,
    * ``always`` — plan → parallel retrieve → verify on every question.
    """
    visible_query = display_text or q
    config = load_config(active_field)

    from palimind.document.agentic import (
        agentic_retrieve,
        resolve_mode,
        should_use_agentic,
    )

    mode = resolve_mode(rag_mode, config)
    use_agentic = mode == "always" or (mode == "auto" and should_use_agentic(visible_query, mode))

    async def rag_stream():
        from palimind.document.engine import _DOC_SYSTEM_PROMPT, DocumentEngine

        system_prompt = None
        if persona:
            system_prompt = f"{persona}\n\n{_DOC_SYSTEM_PROMPT}"

        if active_sess_id:
            await asyncio.to_thread(
                append_message_to_session,
                active_field,
                active_sess_id,
                "user",
                visible_query,
                extra={"attachments": attachments} if attachments else None,
            )

        engine = DocumentEngine(active_field, ollama_url, chat_model, rerank=rerank)

        indexed_total = -1
        try:
            from palimind import knowledge as knowledge_mod

            indexed_total = int(
                knowledge_mod.list_files(active_field, limit=1).get("total") or 0
            )
        except Exception:  # noqa: BLE001 - diagnostics must not block the turn
            indexed_total = -1

        if use_agentic:
            yield _reasoning("Agentic RAG — planning document searches")
        else:
            yield _reasoning("Document Mode — searching indexed documents only")
        if indexed_total >= 0:
            yield _reasoning(
                f"Space: {active_field.name} · {indexed_total} indexed file(s)"
            )
        yield _reasoning("Loading document knowledge graph...")
        try:
            graph = await asyncio.to_thread(engine.ensure_graph)
            if graph:
                yield _reasoning(
                    f"Graph ready: {len(graph.nodes)} nodes, {len(graph.edges)} connections"
                )
        except Exception as e:
            print(f"Graph load error: {e}")

        retrieval_limit = int(config.get("retrieval_limit", 10))
        retrieval_limit = max(4, retrieval_limit)
        context: dict[str, Any]

        if use_agentic:
            yield _reasoning(
                "Planning sub-queries, then searching in parallel "
                f"(max {int(config.get('agentic_rag_max_subqueries', 6))} lanes)..."
            )
            try:
                context = await asyncio.to_thread(
                    agentic_retrieve,
                    engine,
                    visible_query,
                    limit=retrieval_limit,
                    files_filter=files_filter,
                    max_subqueries=int(config.get("agentic_rag_max_subqueries", 6)),
                    # Auto mode is a one-round plan: it keeps multi-hop breadth
                    # without paying for a second planner/sufficiency call.
                    # Explicit "always" keeps the configured thoroughness.
                    max_rounds=(
                        max(1, int(config.get("agentic_rag_max_rounds", 1)))
                        if mode == "always"
                        else 1
                    ),
                    token_budget=config.get("context_token_budget"),
                    parent_retrieval=bool(config.get("parent_retrieval", True)),
                    parent_max_tokens=int(config.get("parent_max_tokens", 1500)),
                    planner_model=engine.light_model or chat_model,
                )
            except Exception as e:
                print(f"[agentic] retrieval failed, falling back to single-shot: {e}")
                yield _reasoning(f"Agentic retrieval failed ({e}) — using single-pass search")
                context = await asyncio.to_thread(
                    engine.retrieve_context,
                    visible_query,
                    limit=retrieval_limit,
                    history=history_to_send,
                    mid_term_summary=mid_term_summary,
                    long_term_episodes=long_term_episodes,
                    files_filter=files_filter,
                )
            else:
                subqueries = context.get("subqueries") or []
                yield _reasoning(
                    "Searched "
                    + str(len(subqueries))
                    + " sub-quer"
                    + ("y" if len(subqueries) == 1 else "ies")
                    + ":\n"
                    + "\n".join(f"  • {s}" for s in subqueries[:8])
                )
                for term in (context.get("lookup_terms") or [])[:4]:
                    yield _reasoning(f"Exact lookup: {term}")
                suff = context.get("sufficiency") or {}
                if suff.get("missing"):
                    yield _reasoning(f"Possible gap: {suff['missing']}")
                yield _reasoning(
                    f"Agentic retrieval complete after {context.get('rounds', 1)} round(s)"
                )
                yield _sse(
                    {
                        "type": "rag_plan",
                        **{
                            k: context.get(k)
                            for k in ("subqueries", "rounds", "plan_source", "lookup_terms")
                        },
                    }
                )
        else:
            yield _reasoning(
                "Running multi-pass hybrid search (semantic + BM25 keyword + graph expansion)..."
            )
            context = await asyncio.to_thread(
                engine.retrieve_context,
                visible_query,
                limit=retrieval_limit,
                history=history_to_send,
                mid_term_summary=mid_term_summary,
                long_term_episodes=long_term_episodes,
                files_filter=files_filter,
            )

        results = context.get("results") or []
        source_files = context.get("sources") or []
        index_error = str(context.get("index_error") or "").strip()
        retrieval_errors = [str(err) for err in (context.get("errors") or []) if str(err)]
        print(
            f"[ask] root={active_field} indexed={indexed_total} "
            f"passages={len(results)} documents={len(source_files)} "
            f"vector={'off' if index_error else 'on'}"
        )
        if files_filter:
            yield _reasoning(f"File filter active: {len(files_filter)} file(s).")
        if index_error:
            yield _reasoning(
                f"Vector lane unavailable ({index_error}) — using keyword and summary lanes."
            )
        else:
            yield _reasoning("Hybrid search: semantic + keyword lanes complete.")
        for err in retrieval_errors[:2]:
            yield _reasoning(f"[retrieval] {err}")
        if results or str(context.get("content") or "").strip():
            yield _reasoning(
                f"Context ready: {len(results)} passage(s) from "
                f"{len(source_files)} document(s)."
            )
        else:
            # Vector + keyword retrieval came back empty. Use the space's
            # summaries/excerpts before deciding there is nothing to answer from.
            yield _reasoning(
                "No passage matched — trying document summaries and excerpts…"
            )
            fallback = await asyncio.to_thread(
                _fallback_context,
                active_field,
                visible_query,
                files_filter,
            )
            if fallback:
                context = fallback
                yield _reasoning(
                    f"Fallback context: {len(fallback.get('results') or [])} "
                    f"document(s) from the space."
                )
            else:
                scope_note = (
                    f"The space **{active_field.name}** has {indexed_total} indexed file(s); "
                    if indexed_total >= 0
                    else ""
                )
                message = (
                    f"I couldn't find anything in this space for that question. {scope_note}"
                    "no indexed passage, summary, or excerpt matched. Try different "
                    "wording, or add sources and run Sync, then ask again."
                )
                yield _reasoning("No indexed content matched this question.")
                yield _sse({"type": "token", "text": message})
                if active_sess_id:
                    await asyncio.to_thread(
                        append_message_to_session,
                        active_field,
                        active_sess_id,
                        "system",
                        message,
                    )
                yield _sse({"type": "done"})
                return

        async for event in _answer_stream(
            engine=engine,
            q=q,
            visible_query=visible_query,
            context=context,
            active_sess_id=active_sess_id,
            active_field=active_field,
            history_to_send=history_to_send,
            mid_term_summary=mid_term_summary,
            long_term_episodes=long_term_episodes,
            system_prompt=system_prompt,
            image_paths=image_paths,
            attachment_context=attachment_context,
        ):
            yield event

    return StreamingResponse(rag_stream(), media_type="text/event-stream")
