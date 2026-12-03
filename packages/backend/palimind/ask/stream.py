"""FlashAsk SSE stream.

The fast path commits to a small, compressed evidence set from the user's
chosen space, answers factual lookups extractively without a model call, and
otherwise streams a short cited answer from whatever model the user picked.
"""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

from fastapi.responses import StreamingResponse

from palimind.ask.flash import (
    _CACHE_VERSION,
    _PROMPT_VERSION,
    answer_cache_get,
    answer_cache_set,
    fast_ask,
    followup_search_query,
    index_fingerprint,
)
from palimind.ask.router import normalize_query
from palimind.ask.speculate import (
    compress_context,
    deep_context,
    is_materially_better,
    should_speculate,
)
from palimind.config import load_config
from palimind.document.stream import _media_refs, _reasoning, _sse, _text_refs
from palimind.memory.session_store import (
    append_message_to_session,
    background_update_memory,
)

_DEEP_INFLIGHT: set[str] = set()
_MAX_DEEP = 2


async def _deep_worker(root_key: str, *args, **kwargs):
    """Run one speculative pass per space at a time; always release the slot."""
    try:
        return await asyncio.to_thread(deep_context, *args, **kwargs)
    except Exception:  # noqa: BLE001 - speculation is optional
        return None
    finally:
        _DEEP_INFLIGHT.discard(root_key)


_FAST_SYSTEM_PROMPT = (
    "You are PaliMind Ask, a fast, strictly grounded assistant for one knowledge space.\n"
    "Answer only from the <documents> block in the user message.\n"
    "Rules:\n"
    "- First sentence: the direct answer.\n"
    "- Then 2-4 short bullets supporting it.\n"
    "- Cite every factual claim with its document number in square brackets, e.g. [2].\n"
    "- No preamble, no repetition, no outside knowledge.\n"
    "- If the documents do not contain the answer, say exactly that.\n"
    "- Keep the whole answer under 180 words."
)


def _sources_from_results(results: list[dict[str, Any]]) -> list[Any]:
    from palimind.generative.citation import Source

    sources: list[Any] = []
    for index, result in enumerate(results, start=1):
        path = str(result.get("file_path") or "")
        if not path:
            continue
        sources.append(
            Source(
                marker=index,
                title=str(result.get("source_title") or Path(path).name),
                kind="document",
                file=path,
                section=str(
                    result.get("section_title") or result.get("main_section") or ""
                ),
                url=str(result.get("source_url") or ""),
                source_id=str(result.get("source_id") or ""),
            )
        )
    return sources


def _user_prompt(query: str, context: str, consulted: int, total: int) -> str:
    return (
        f"<documents consulted=\"{consulted}/{total}\">\n"
        f"{context}\n"
        "</documents>\n\n"
        f"Question: {query}\n\n"
        "Answer from the documents above. Cite [n] for every factual claim."
    )


_META_SOURCE_LIMIT = 8


def _meta_sources(
    sources: list[Any] | None,
    results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Normalize Source objects, citation dicts or result rows for the UI."""
    pages: dict[tuple[str, str], Any] = {}
    for result in results:
        file = str(result.get("file_path") or "")
        section = str(result.get("section_title") or result.get("main_section") or "")
        if file:
            pages.setdefault((file, section), result.get("page_number"))

    payload: list[dict[str, Any]] = []
    for source in sources or []:
        if isinstance(source, dict):
            file = str(source.get("file") or source.get("file_path") or "")
            section = str(source.get("section") or "")
            title = str(source.get("title") or "")
            url = str(source.get("url") or "")
            page = source.get("page")
            source_id = str(source.get("source_id") or "")
        else:
            file = str(getattr(source, "file", "") or getattr(source, "file_path", "") or "")
            section = str(getattr(source, "section", "") or "")
            title = str(getattr(source, "title", "") or "")
            url = str(getattr(source, "url", "") or "")
            page = getattr(source, "page", None)
            source_id = str(getattr(source, "source_id", "") or "")
        if not file:
            continue
        if page is None:
            page = pages.get((file, section))
        payload.append(
            {
                "file": file,
                "title": title or Path(file).name,
                "section": section,
                "page": page,
                "url": url,
                "source_id": source_id,
            }
        )
        if len(payload) >= _META_SOURCE_LIMIT:
            return payload

    if payload:
        return payload
    for result in results[:_META_SOURCE_LIMIT]:
        file = str(result.get("file_path") or "")
        if not file:
            continue
        section = str(result.get("section_title") or result.get("main_section") or "")
        payload.append(
            {
                "file": file,
                "title": str(result.get("source_title") or Path(file).name),
                "section": section,
                "page": result.get("page_number"),
                "url": str(result.get("source_url") or ""),
                "source_id": str(result.get("source_id") or ""),
            }
        )
    return payload


def _ask_meta_event(
    packet: dict[str, Any] | None,
    *,
    model: str,
    cached: bool,
    sources: list[Any] | None = None,
    results: list[dict[str, Any]] | None = None,
    consulted: int | None = None,
    total_files: int | None = None,
    passages: int | None = None,
) -> dict[str, Any]:
    """Grounding footer metadata; tolerant of handcrafted test packets."""
    packet = packet or {}
    context = packet.get("context") or {}
    local_results = list(results if results is not None else context.get("results") or [])
    if sources is None:
        sources = _sources_from_results(local_results)

    unique_files = {
        str(result.get("file_path") or "")
        for result in local_results
        if result.get("file_path")
    }
    for source in sources:
        if isinstance(source, dict):
            file = source.get("file") or source.get("file_path")
        else:
            file = getattr(source, "file", "")
        if file:
            unique_files.add(str(file))
    if consulted is None:
        value = context.get("consulted")
        consulted = int(value) if value is not None else len(unique_files)
    if total_files is None:
        value = context.get("total_files")
        total_files = int(value) if value is not None else int(consulted or 0)
    if passages is None:
        value = context.get("total_results")
        passages = int(value) if value is not None else len(local_results)
    try:
        confidence = round(float(packet.get("confidence") or 0.0), 3)
    except (TypeError, ValueError):
        confidence = 0.0

    return {
        "type": "ask_meta",
        "grounded": bool(local_results or sources or packet.get("instant")),
        "instant": bool(packet.get("instant")),
        "early_exit": bool(packet.get("early_exit")),
        "cached": bool(cached),
        "consulted": int(consulted or 0),
        "total_files": int(total_files or 0),
        "sources": _meta_sources(sources, local_results),
        "passages": int(passages or 0),
        "confidence": confidence,
        "kind": str(packet.get("kind") or "answer"),
        "model": model,
    }


async def flash_ask_stream(
    q: str,
    active_sess_id: str | None,
    history_to_send: list[dict] | None,
    mid_term_summary: str | None,
    ollama_url: str,
    chat_model: str,
    active_field: Path,
    files_filter: list[str] | None = None,
    attachment_context: str = "",
    display_text: str | None = None,
) -> StreamingResponse:
    """SSE stream for Ask → Fast (FlashAsk)."""
    visible = (display_text or q or "").strip()
    config = load_config(active_field)
    embed_model = str(config.get("embed_model") or "")
    deadline_ms = int(config.get("ask_fast_deadline_ms", 220) or 220)
    num_ctx = min(int(config.get("num_ctx") or 8192), 8192)
    speculate_enabled = bool(config.get("ask_speculate", True))
    speculate_grace_ms = int(config.get("ask_speculate_grace_ms", 90) or 90)

    async def gen():
        if active_sess_id:
            await asyncio.to_thread(
                append_message_to_session,
                active_field,
                active_sess_id,
                "user",
                visible,
            )

        yield _reasoning("FlashAsk — fast retrieval, no planner")
        started = time.perf_counter()
        search_query = followup_search_query(visible, history_to_send)

        cache_key = None
        cached_answer = None
        try:
            cache_key = (
                _CACHE_VERSION,
                _PROMPT_VERSION,
                str(active_field),
                index_fingerprint(active_field),
                normalize_query(visible),
                normalize_query(search_query),
                chat_model,
                tuple(sorted(files_filter or [])),
            )
            cached_answer = answer_cache_get(cache_key)
        except Exception:  # noqa: BLE001 - caching is optional
            cached_answer = None

        if cached_answer:
            text = str(cached_answer.get("text") or "")
            cached_refs = list(cached_answer.get("refs") or [])
            cached_payload = cached_answer.get("payload")
            cached_consulted = cached_answer.get("consulted")
            cached_total_files = cached_answer.get("total_files")
            cached_sources = list((cached_payload or {}).get("sources") or [])
            if not cached_sources:
                cached_sources = [
                    {"file": str(path)}
                    for path in cached_answer.get("source_files") or []
                    if path
                ]
            yield _reasoning("Answer cache hit — no retrieval or model call.")
            if cached_refs:
                yield _sse({"type": "citations", "citations": cached_refs})
            if text:
                yield _sse({"type": "token", "text": text})
            if cached_payload:
                yield _sse({"type": "citation_map", **cached_payload})
            if text:
                yield _sse({"type": "answer_final", "text": text})
            yield _sse(
                {
                    "type": "ask_timings",
                    "retrieve_ms": 0,
                    "ttft_ms": 0,
                    "total_ms": 0,
                    "prompt_tokens": 0,
                    "output_tokens": 0,
                    "cached": True,
                    "kind": cached_answer.get("kind") or "answer",
                    "instant": bool(cached_answer.get("instant")),
                    "early_exit": bool(cached_answer.get("early_exit")),
                    "consulted": cached_consulted,
                    "total_files": cached_total_files,
                    "stages": {},
                    "model": chat_model,
                }
            )
            yield _sse(
                _ask_meta_event(
                    {
                        "kind": cached_answer.get("kind") or "answer",
                        "instant": cached_answer.get("instant"),
                        "early_exit": cached_answer.get("early_exit"),
                        "confidence": cached_answer.get("confidence"),
                    },
                    model=chat_model,
                    cached=True,
                    sources=cached_sources,
                    results=[],
                    consulted=cached_consulted,
                    total_files=cached_total_files,
                    passages=cached_answer.get("passages"),
                )
            )
            if active_sess_id and text:
                await asyncio.to_thread(
                    append_message_to_session,
                    active_field,
                    active_sess_id,
                    "system",
                    text,
                    sources=list(cached_answer.get("source_files") or []),
                    citations=cached_payload,
                )
            yield _sse({"type": "done"})
            return

        try:
            packet = await asyncio.to_thread(
                fast_ask,
                active_field,
                visible,
                files_filter=files_filter,
                ollama_url=ollama_url,
                embed_model=embed_model,
                deadline_ms=deadline_ms,
                search_query=search_query,
            )
        except Exception as exc:  # noqa: BLE001
            message = f"**Ask failed:** could not read this space ({exc})."
            yield _sse({"type": "token", "text": message})
            yield _sse({"type": "answer_final", "text": message})
            yield _sse({"type": "done"})
            return

        retrieve_ms = int(float(packet.get("timings", {}).get("retrieve_ms") or 0))
        stages = dict(packet.get("timings") or {})
        early_exit = bool(packet.get("early_exit"))
        context = packet.get("context") or {}
        results = list(context.get("results") or [])
        unique_files = {
            str(result.get("file_path") or "")
            for result in results
            if result.get("file_path")
        }
        consulted_raw = context.get("consulted")
        consulted = (
            int(consulted_raw) if consulted_raw is not None else len(unique_files)
        )
        total_raw = context.get("total_files")
        total_files = int(total_raw) if total_raw is not None else consulted
        cached = bool(packet.get("cached"))
        if early_exit:
            yield _reasoning(
                f"FTS early answer in {retrieve_ms} ms — no embedding, no model call."
            )
        else:
            yield _reasoning(
                f"{'Cache hit' if cached else 'Retrieved'} in {retrieve_ms} ms · "
                f"{len(results)} passage(s) · confidence {packet['confidence']:.2f}"
            )

        if not results:
            message = (
                f"I couldn't find anything in **{active_field.name}** for that question. "
                "No indexed passage or summary matched. Try different wording, or add "
                "sources and run Sync."
            )
            yield _reasoning("No indexed content matched.")
            yield _sse({"type": "token", "text": message})
            yield _sse({"type": "answer_final", "text": message})
            yield _sse(
                _ask_meta_event(
                    packet,
                    model=chat_model,
                    cached=cached,
                    sources=[],
                    results=[],
                    consulted=0,
                    total_files=total_files,
                    passages=0,
                )
            )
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

        refs = _text_refs(results)
        media = _media_refs(results)
        if media:
            yield _sse({"type": "media_citations", "citations": media})
        if refs:
            yield _sse({"type": "citations", "citations": refs})

        sources = _sources_from_results(results)
        instant = packet.get("instant")

        if instant:
            yield _reasoning(
                "Instant extractive answer — the passage already contains the answer, "
                "so no model call is needed."
            )
            text = str(instant["text"])
            yield _sse({"type": "token", "text": text})
            final_text = text
            payload = None
            try:
                from palimind.generative.citation import finalize_citations

                result = finalize_citations(text, sources)
                final_text = result.text
                payload = result.to_dict()
                yield _sse({"type": "citation_map", **payload})
                if final_text != text:
                    yield _sse({"type": "answer_final", "text": final_text})
            except Exception:  # noqa: BLE001 - the extractive answer still stands
                pass

            total_ms = round((time.perf_counter() - started) * 1000)
            yield _reasoning(f"Answered in {total_ms} ms without a model.")
            yield _sse({"type": "answer_final", "text": final_text})
            yield _sse(
                {
                    "type": "ask_timings",
                    "retrieve_ms": retrieve_ms,
                    "ttft_ms": retrieve_ms,
                    "total_ms": total_ms,
                    "prompt_tokens": 0,
                    "output_tokens": 0,
                    "cached": cached,
                    "kind": packet["kind"],
                    "instant": True,
                    "early_exit": early_exit,
                    "consulted": consulted,
                    "total_files": total_files,
                    "stages": stages,
                    "model": chat_model,
                }
            )
            yield _sse(
                _ask_meta_event(
                    packet,
                    model=chat_model,
                    cached=cached,
                    sources=sources,
                    results=results,
                    consulted=consulted,
                    total_files=total_files,
                    passages=len(results),
                )
            )
            source_files = [str(source.file or "") for source in sources]
            if cache_key:
                answer_cache_set(
                    cache_key,
                    {
                        "text": final_text,
                        "refs": refs,
                        "payload": payload,
                        "source_files": source_files,
                        "instant": True,
                        "early_exit": early_exit,
                        "kind": packet["kind"],
                        "confidence": packet.get("confidence"),
                        "consulted": consulted,
                        "total_files": total_files,
                        "passages": len(results),
                    },
                )
            if active_sess_id:
                await asyncio.to_thread(
                    append_message_to_session,
                    active_field,
                    active_sess_id,
                    "system",
                    final_text,
                    sources=source_files,
                    citations=payload,
                )
                asyncio.create_task(
                    background_update_memory(
                        active_field, active_sess_id, visible, final_text
                    )
                )
            yield _sse({"type": "done"})
            return

        # ── Model path: the user's chosen model, small prompt, capped output ──
        context_text = str(context.get("content") or "")
        prompt_consulted = consulted
        prompt_total = max(total_files, consulted)
        if attachment_context:
            context_text = f"{context_text}\n\n{attachment_context}".strip()
            prompt_consulted += 1
            prompt_total = max(prompt_total, prompt_consulted)
        prompt = _user_prompt(
            visible,
            context_text,
            prompt_consulted,
            prompt_total,
        )
        history = list(history_to_send or [])[-4:]

        from palimind.generative.responder import aiter_stream, generate_response_stream

        deep_task = None
        root_key = str(active_field)
        if (
            speculate_enabled
            and should_speculate(packet)
            and root_key not in _DEEP_INFLIGHT
            and len(_DEEP_INFLIGHT) < _MAX_DEEP
        ):
            yield _reasoning("Speculative deep pass running alongside the answer…")
            _DEEP_INFLIGHT.add(root_key)
            deep_task = asyncio.create_task(
                _deep_worker(
                    root_key,
                    active_field,
                    visible,
                    ollama_url=ollama_url,
                    chat_model=chat_model,
                    history=history_to_send,
                    files_filter=files_filter,
                )
            )

        def open_stream(prompt_text: str):
            return aiter_stream(
                generate_response_stream(
                    prompt_text,
                    "",
                    [],
                    ollama_url,
                    chat_model,
                    _FAST_SYSTEM_PROMPT,
                    history=history,
                    is_chat_only=True,
                    num_ctx=num_ctx,
                    num_predict=int(packet.get("output_tokens") or 360),
                    think=False,
                    keep_alive="30m",
                )
            )

        yield _reasoning(f"Drafting with {chat_model}…")
        full_text = ""
        ttft_ms = 0
        restarted = False
        try:
            agen = open_stream(prompt)
            try:
                first_token = await agen.__anext__()
            except StopAsyncIteration:
                first_token = None

            if deep_task is not None:
                # The deep pass almost always finishes inside the model's
                # time-to-first-token. Wait a short grace period, then either
                # restart before showing anything or commit to the fast answer.
                if not deep_task.done():
                    try:
                        await asyncio.wait_for(
                            asyncio.shield(deep_task),
                            timeout=max(0.0, speculate_grace_ms / 1000.0),
                        )
                    except Exception:  # noqa: BLE001 - speculation is optional
                        pass
                if deep_task.done() and not deep_task.cancelled():
                    try:
                        deep = deep_task.result()
                    except Exception:  # noqa: BLE001
                        deep = {}
                    if (
                        deep
                        and deep.get("results")
                        and is_materially_better(packet["context"], deep, visible)
                    ):
                        yield _reasoning(
                            "Deep pass found materially better evidence — "
                            "restarting before the first token is shown."
                        )
                        try:
                            await agen.aclose()
                        except Exception:  # noqa: BLE001
                            pass
                        deep_text, deep_results, deep_sources = compress_context(
                            deep,
                            visible,
                            token_budget=int(packet.get("context_tokens") or 1200),
                        )
                        if deep_results and deep_sources:
                            results = deep_results
                            sources = _sources_from_results(results)
                            refs = _text_refs(results)
                            if refs:
                                yield _sse({"type": "citations", "citations": refs})
                            consulted = len(
                                {
                                    str(result.get("file_path") or "")
                                    for result in results
                                    if result.get("file_path")
                                }
                            )
                            context_text = deep_text
                            prompt = _user_prompt(
                                visible,
                                context_text,
                                consulted,
                                max(total_files, consulted),
                            )
                            agen = open_stream(prompt)
                            try:
                                first_token = await agen.__anext__()
                            except StopAsyncIteration:
                                first_token = None
                            restarted = True
                if deep_task is not None:
                    if not deep_task.done():
                        # Let it finish in the background; it releases its slot
                        # when the worker returns. Never cancel a to_thread task
                        # and free the slot while its thread is still running.
                        yield _reasoning(
                            "Deep pass still running — committing to the fast answer."
                        )
                    elif not deep_task.cancelled() and not restarted:
                        yield _reasoning(
                            "Deep pass finished; the fast evidence already covered it."
                        )

            if first_token:
                ttft_ms = round((time.perf_counter() - started) * 1000)
                full_text += first_token
                yield _sse({"type": "token", "text": first_token})
            async for token in agen:
                if not full_text:
                    ttft_ms = round((time.perf_counter() - started) * 1000)
                full_text += token
                yield _sse({"type": "token", "text": token})
        except Exception as exc:  # noqa: BLE001
            if not full_text:
                full_text = f"**Ask failed:** {exc}"
                yield _sse({"type": "token", "text": full_text})
            yield _sse({"type": "error", "text": str(exc)})
        # The speculative task is allowed to finish; its per-space slot is
        # released by _deep_worker, which bounds concurrent deep retrievals.
        final_text = full_text
        payload = None
        try:
            from palimind.generative.citation import finalize_citations

            result = finalize_citations(full_text, sources)
            final_text = result.text
            payload = result.to_dict()
            yield _sse({"type": "citation_map", **payload})
            if final_text != full_text:
                yield _sse({"type": "answer_final", "text": final_text})
        except Exception:  # noqa: BLE001
            pass

        total_ms = round((time.perf_counter() - started) * 1000)
        yield _reasoning(
            f"FlashAsk: {retrieve_ms} ms retrieval · {ttft_ms} ms to first token · "
            f"{total_ms / 1000:.1f}s total"
        )
        yield _sse({"type": "answer_final", "text": final_text})
        yield _sse(
            {
                "type": "ask_timings",
                "retrieve_ms": retrieve_ms,
                "ttft_ms": ttft_ms,
                "total_ms": total_ms,
                "prompt_tokens": max(1, len(prompt) // 4),
                "output_tokens": max(0, len(final_text) // 4),
                "cached": cached,
                "kind": packet["kind"],
                "instant": False,
                "early_exit": early_exit,
                "consulted": consulted,
                "total_files": total_files,
                "stages": stages,
                "model": chat_model,
            }
        )
        yield _sse(
            _ask_meta_event(
                packet,
                model=chat_model,
                cached=cached,
                sources=sources,
                results=results,
                consulted=consulted,
                total_files=total_files,
                passages=len(results),
            )
        )
        print(
            f"[ask] flash model={chat_model} kind={packet['kind']} "
            f"retrieve={retrieve_ms}ms ttft={ttft_ms}ms total={total_ms}ms "
            f"prompt_tokens≈{max(1, len(prompt) // 4)} cached={cached}"
        )

        source_files = [str(source.file or "") for source in sources]
        if cache_key and final_text:
            answer_cache_set(
                cache_key,
                {
                    "text": final_text,
                    "refs": refs,
                    "payload": payload,
                    "source_files": source_files,
                    "instant": False,
                    "early_exit": early_exit,
                    "kind": packet["kind"],
                    "confidence": packet.get("confidence"),
                    "consulted": consulted,
                    "total_files": total_files,
                    "passages": len(results),
                },
            )
        if active_sess_id and final_text:
            await asyncio.to_thread(
                append_message_to_session,
                active_field,
                active_sess_id,
                "system",
                final_text,
                sources=source_files,
                citations=payload,
            )
            asyncio.create_task(
                background_update_memory(
                    active_field, active_sess_id, visible, final_text
                )
            )
        yield _sse({"type": "done"})

    return StreamingResponse(gen(), media_type="text/event-stream")
