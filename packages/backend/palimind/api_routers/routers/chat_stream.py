"""Chat streaming endpoints and the in-flight stream registry.

The heavy lifting (RAG, MoE, document mode) lives in the llm/document modules.
This router owns the SSE wrapper, the Stop endpoint, prompt coaching and the
side-by-side comparison stream. Monkeyspatchable collaborators
(``_chat_root``, ``_global_chat_config``, ``llm_mode_stream``, …) are read from
``palimind.api_server`` at call time so existing tests keep their hooks.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass
from dataclasses import field as _dc_field
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from palimind.events import hub as event_hub
from palimind.events import sse as event_sse
from palimind.memory.session_store import load_sessions

router = APIRouter(prefix="/api", tags=["chat"])


def _server() -> Any:
    from palimind import api_server as server

    return server


async def _agent_scope_chat(
    scope: str,
    q: str,
    session_id: str | None,
    entry: _ChatStreamEntry | None = None,
    display_text: str | None = None,
    attachment_ids: str | None = None,
    reply_to: int | None = None,
) -> StreamingResponse:
    """Route a chat to an agent, or to any agent mentioned in the message.

    The agent's conversations are stored in its own private session store, so
    they never mix with global or knowledge-base chat. A message may call a
    different agent with ``@name``; the reply stays in the same conversation
    and records the responding agent in its message metadata.
    """
    from palimind.agents.registry import get_registry
    from palimind.agents.service import agent_sse_stream
    from palimind.config import load_global_config

    server = _server()
    agent_id = scope.split(":", 1)[1].strip()
    defn = get_registry().get_by_id(agent_id)
    if defn is None or not defn.enabled:

        async def err_stream():
            msg = "Agent not found" if defn is None else "Agent is disabled"
            yield f"data: {json.dumps({'type': 'error', 'text': msg})}\n\n"
            yield f"data: {json.dumps({'type': 'done'})}\n\n"

        return StreamingResponse(err_stream(), media_type="text/event-stream")

    responder = defn
    agent_input = q
    candidate, stripped = server._split_agent_mention(q)
    if candidate:
        other = get_registry().get(candidate)
        if other is not None and other.enabled:
            responder = other
            agent_input = stripped

    server._ensure_agent_sessions(agent_id)
    global_cfg = load_global_config()
    ollama_url = global_cfg.get("ollama_base_url", "http://localhost:11434")
    from palimind.agents.providers.resolver import resolve_agent_model

    resolved = await asyncio.to_thread(
        resolve_agent_model,
        responder,
        global_chat_model=str(global_cfg.get("chat_model") or ""),
        ollama_url=ollama_url,
    )
    if not resolved.ok:

        async def model_error_stream():
            yield f"data: {json.dumps({'type': 'agent:model_notice', 'kind': resolved.error, 'provider': resolved.provider, 'model': resolved.model, 'action': resolved.action, 'message': resolved.message})}\n\n"
            yield f"data: {json.dumps({'type': 'error', 'text': resolved.message})}\n\n"
            yield f"data: {json.dumps({'type': 'done'})}\n\n"

        return StreamingResponse(model_error_stream(), media_type="text/event-stream")
    model = resolved.model
    ollama_url = resolved.base_url
    agent_attachments: list[dict] | None = None
    if attachment_ids:
        from palimind.uploads import build_attachment_context, resolve_attachments

        resolved_attachments = await asyncio.to_thread(resolve_attachments, attachment_ids)
        agent_attachments = resolved_attachments.get("attachments") or None
        context = build_attachment_context(resolved_attachments)
        if context:
            agent_input = f"{agent_input}\n\n{context}".strip()
    agent_root = server._agent_chat_root(agent_id)
    session_id = await server._resolve_chat_session(agent_root, session_id)
    if entry is not None:
        entry.bind(
            agent_root,
            session_id,
            mode="agent",
            mode_params={"agent_name": responder.name, "agent_id": responder.id},
        )
    return await agent_sse_stream(
        agent_root,
        responder.name,
        agent_input or "Run your task.",
        session_id,
        ollama_url,
        model,
        working_root=None,
        prefix_mention=False,
        chat_style=True,
        display_input=display_text,
        reply_to=reply_to,
        attachments=agent_attachments,
    )


# ── Chat stream registry (session event + Stop) ─────────────────────────
_STREAM_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


@dataclass
class _ChatStreamEntry:
    """Server-side view of one in-flight /api/chat stream.

    ``text`` mirrors the answer the client has been sent (same rules as the
    frontend stream reducer), so Stop can persist exactly what the user saw.
    """

    stream_id: str
    root: Path | None = None
    session_id: str | None = None
    mode: str = ""
    mode_params: dict | None = None
    text: str = ""
    sources: list[str] | None = None
    citations: dict | None = None
    started: bool = False
    finished: bool = False
    cancelled: bool = False
    stop_lock: asyncio.Lock = _dc_field(default_factory=asyncio.Lock)
    stop_result: dict | None = None

    def bind(
        self,
        root: Path | None,
        session_id: str | None,
        mode: str = "",
        mode_params: dict | None = None,
    ) -> None:
        self.root = root
        self.session_id = session_id
        self.mode = mode
        self.mode_params = mode_params

    def observe(self, chunk: Any) -> None:
        """Track the visible answer from one SSE chunk."""
        if isinstance(chunk, bytes | memoryview):
            chunk = bytes(chunk).decode("utf-8", "replace")
        for line in str(chunk).splitlines():
            if not line.startswith("data:"):
                continue
            try:
                event = json.loads(line[5:].strip())
            except (ValueError, TypeError):
                continue
            if isinstance(event, dict):
                self._apply(event)

    def _apply(self, event: dict) -> None:
        etype = event.get("type")
        text = event.get("text")
        if etype == "token" or (etype == "agent:token" and not event.get("reset")):
            if isinstance(text, str):
                self.text += text
        elif etype == "agent:token":
            self.text = ""
        elif etype == "answer_final":
            if isinstance(text, str) and text:
                self.text = text
        elif etype == "agent:completed":
            output = str(event.get("output") or "").strip()
            if output:
                self.text = output
        elif etype == "citation_map":
            self.citations = {k: v for k, v in event.items() if k != "type"}
            if isinstance(text, str) and text:
                self.text = text
        elif etype == "sources":
            srcs = event.get("sources")
            self.sources = [str(x) for x in srcs] if isinstance(srcs, list) else None
        elif etype == "done":
            self.finished = True


_CHAT_STREAMS: dict[str, _ChatStreamEntry] = {}


def _register_chat_stream(stream_id: str | None) -> _ChatStreamEntry:
    sid = (stream_id or "").strip()
    if not _STREAM_ID_RE.match(sid) or sid in _CHAT_STREAMS:
        sid = uuid.uuid4().hex
    entry = _ChatStreamEntry(stream_id=sid)
    _CHAT_STREAMS[sid] = entry
    return entry


def _unregister_chat_stream(entry: _ChatStreamEntry) -> None:
    if _CHAT_STREAMS.get(entry.stream_id) is entry:
        del _CHAT_STREAMS[entry.stream_id]


async def _resolve_chat_session(root: Path, session_id: str | None) -> str | None:
    """Session a turn is stored in: the requested one, else the store's active one.

    Mirrors ``get_hierarchical_memory`` so every chat path (including @agent
    mentions) persists a brand-new chat's first turn.
    """
    if session_id:
        return session_id
    try:
        data = await asyncio.to_thread(load_sessions, root)
        return data.get("active_session_id")
    except Exception:
        return None


async def _tracked_chat_sse(entry: _ChatStreamEntry, inner):
    """Wrap a chat SSE body: announce the session, mirror the answer, honour Stop.

    Every frame is persisted under ``chat:<stream_id>`` with a monotonic event
    id, so a dropped connection can resume with ``Last-Event-ID`` via
    ``GET /api/streams/{stream_id}/events``.
    """
    stream_key = f"chat:{entry.stream_id}"
    try:
        session_event = {
            "type": "session",
            "id": entry.session_id,
            "stream_id": entry.stream_id,
        }
        stored = await event_hub.publish(stream_key, session_event)
        yield event_sse.format_event(stored)
        async for chunk in inner:
            # The generator has run past its user-message append once it yields.
            entry.started = True
            if entry.cancelled:
                break
            event = event_sse.parse_data(chunk)
            if event is not None:
                persist = not (entry.mode == "ask_fast" and event.get("type") == "token")
                stored = await event_hub.publish(stream_key, event, persist=persist)
                chunk = event_sse.format_event(stored)
            entry.observe(chunk)
            yield chunk
        if entry.cancelled:
            # Stop already saved the partial answer; closing the generator runs
            # its ``finally`` now (its duplicate append is dropped by the store).
            aclose = getattr(inner, "aclose", None)
            if aclose is not None:
                try:
                    await aclose()
                except Exception:
                    pass
    finally:
        _unregister_chat_stream(entry)


@router.post("/chat/coach")
async def chat_coach(req: Request):
    """Rewrite a draft prompt with the local chat model."""
    from fastapi import HTTPException

    try:
        body = await req.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON body") from None
    text = str((body or {}).get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="text is required")
    config = _server()._global_chat_config()
    ollama_url = str(config.get("ollama_base_url") or "http://localhost:11434")
    chat_model = str(config.get("chat_model") or "llama3")
    system_prompt = (
        "You are a prompt coach. Rewrite the user's draft prompt so it is clearer, "
        "more specific and more likely to produce a great answer. Preserve the user's "
        "intent and language. Add only the necessary context: audience, constraints, "
        "desired format and success criteria. Do not answer the prompt. Return only the "
        "rewritten prompt, with no preamble or commentary."
    )
    from palimind.generative.responder import generate_response, generate_response_stream

    def run() -> str:
        stream = generate_response_stream(
            text,
            "",
            [],
            ollama_url,
            chat_model,
            system_prompt,
            is_chat_only=True,
        )
        return generate_response(stream).strip()

    try:
        prompt = await asyncio.to_thread(run)
    except Exception as exc:  # noqa: BLE001 - surface a clear local-model error
        raise HTTPException(status_code=500, detail=f"Could not improve the prompt: {exc}") from exc
    if not prompt:
        raise HTTPException(status_code=500, detail="The local model returned an empty prompt")
    return {"prompt": prompt[:4000]}


@router.post("/chat/stop")
async def chat_stop(stream_id: str):
    """Stop a chat stream and persist its partial answer before responding.

    Idempotent. Response: ``{"status": "stopped" | "finished" | "not_found",
    "persisted": bool, "session_id": str | null}``. ``persisted`` is true when
    this call wrote the partial answer; the stream's own late save of the
    same turn is suppressed so the answer is stored exactly once.
    """
    from palimind.memory.session_store import persist_stopped_turn

    entry = _CHAT_STREAMS.get(stream_id)
    if entry is None:
        return {"status": "not_found", "persisted": False, "session_id": None}
    async with entry.stop_lock:
        if entry.stop_result is not None:
            return {**entry.stop_result, "persisted": False}
        entry.cancelled = True
        persisted = False
        status = "finished" if entry.finished else "stopped"
        if not entry.finished and entry.started and entry.root is not None and entry.session_id:
            try:
                persisted = await asyncio.to_thread(
                    persist_stopped_turn,
                    entry.root,
                    entry.session_id,
                    entry.text,
                    sources=entry.sources,
                    mode=entry.mode,
                    mode_params=entry.mode_params,
                    citations=entry.citations,
                )
            except Exception as exc:
                print(f"[chat] failed to save stopped turn: {exc}")
        entry.stop_result = {
            "status": status,
            "persisted": persisted,
            "session_id": entry.session_id,
        }
        return entry.stop_result


@router.get("/compare/stream")
async def compare_stream(q: str, model: str, model2: str):
    """Side-by-side model comparison.

    Streams one prompt to two models at once as ``left`` / ``right`` token
    events (plain LLM chat, no RAG and no history, nothing persisted). The
    frontend shows both columns and lets the user promote the winner.
    """
    config = _server()._global_chat_config()
    ollama_url = str(config.get("ollama_base_url") or "http://localhost:11434")

    def _sse(payload: dict) -> str:
        return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"

    async def gen():
        import asyncio

        from palimind.generative.responder import aiter_stream, generate_response_stream

        async def pump(side: str, model_id: str, sink: asyncio.Queue):
            try:
                stream = generate_response_stream(
                    query=q,
                    context="",
                    image_paths=[],
                    ollama_url=ollama_url,
                    chat_model=model_id,
                    system_prompt="You are a helpful local assistant.",
                    history=[],
                    is_chat_only=True,
                    num_ctx=config.get("num_ctx"),
                )
                async for token in aiter_stream(stream):
                    if token:
                        await sink.put({"side": side, "text": token})
                await sink.put({"side": side, "done": True})
            except Exception as exc:  # noqa: BLE001
                await sink.put({"side": side, "error": f"{model_id}: {exc}", "done": True})

        sink: asyncio.Queue = asyncio.Queue()
        tasks = [
            asyncio.create_task(pump("left", str(model).strip(), sink)),
            asyncio.create_task(pump("right", str(model2).strip(), sink)),
        ]
        finished = 0
        try:
            while finished < 2:
                event = await sink.get()
                if event.get("done"):
                    finished += 1
                    if event.get("error"):
                        yield _sse({"type": event["side"], "error": event["error"]})
                    else:
                        yield _sse({"type": event["side"], "done": True})
                elif event.get("error"):
                    yield _sse({"type": event["side"], "error": event["error"]})
                else:
                    yield _sse({"type": event["side"], "text": event["text"]})
            yield _sse({"type": "done"})
        finally:
            for task in tasks:
                task.cancel()

    return StreamingResponse(gen(), media_type="text/event-stream")


@router.get("/chat")
async def chat_stream(
    q: str,
    session_id: str | None = None,
    files: str | None = None,
    attachment_ids: str | None = None,
    chat_mode: str = "document",
    web_search: str = "true",
    llm_sub_mode: str | None = None,
    scope: str = "field",
    rerank: bool | None = None,
    stream_id: str | None = None,
    display_query: str | None = None,
    rag_mode: str | None = None,
    reply_to: int | None = None,
    regenerate_from: int | None = None,
    model: str | None = None,
    save_space_id: str | None = None,
):
    """Chat SSE stream.

    The first event is always ``{"type": "session", "id": <session id or
    null>, "stream_id": <id>}`` so the client knows which conversation the
    turn belongs to (a brand-new chat has no id client-side) and which id to
    pass to ``POST /api/chat/stop``. ``stream_id`` may be supplied by the
    client so Stop works even before that first event arrives.
    """
    entry = _register_chat_stream(stream_id)
    try:
        response = await _chat_stream_response(
            entry,
            q,
            session_id,
            files,
            attachment_ids,
            chat_mode,
            web_search,
            llm_sub_mode,
            scope,
            rerank,
            display_query,
            rag_mode,
            reply_to,
            regenerate_from,
            model,
            save_space_id,
        )
    except BaseException:
        _unregister_chat_stream(entry)
        raise
    response.body_iterator = _tracked_chat_sse(entry, response.body_iterator)
    return response


async def _chat_stream_response(
    entry: _ChatStreamEntry,
    q: str,
    session_id: str | None,
    files: str | None,
    attachment_ids: str | None,
    chat_mode: str,
    web_search: str,
    llm_sub_mode: str | None,
    scope: str,
    rerank: bool | None,
    display_query: str | None = None,
    rag_mode: str | None = None,
    reply_to: int | None = None,
    regenerate_from: int | None = None,
    model: str | None = None,
    save_space_id: str | None = None,
) -> StreamingResponse:
    server = _server()
    display_text = (display_query or "").strip() or None
    if scope.startswith("agent:"):
        return await _agent_scope_chat(
            scope,
            q,
            session_id,
            entry,
            display_text=display_text,
            attachment_ids=attachment_ids,
            reply_to=reply_to,
        )

    root = server._chat_root(scope)
    if root is None:

        async def err_stream():
            yield f"data: {json.dumps({'type': 'error', 'text': 'No active knowledge base'})}\n\n"

        return StreamingResponse(err_stream(), media_type="text/event-stream")

    is_global_chat = scope == "chat"
    if is_global_chat:
        # Global chat never queries documents — plain LLM only.
        chat_mode = "llm"
        config = server._global_chat_config()
    else:
        from palimind.config import load_config

        config = load_config(root)
    from palimind.core.persona import persona_block

    ollama_url = config.get("ollama_base_url", "http://localhost:11434")
    chat_model = config.get("chat_model", "llama3")
    # Per-request override: the side-by-side comparison promotes its winner
    # by re-sending the prompt with this parameter.
    model_override = (model or "").strip()
    if model_override:
        chat_model = model_override
    embed_model = config.get("embed_model", "bge-m3")
    persona = persona_block(root) if not is_global_chat else ""

    from palimind.uploads import build_attachment_context, resolve_attachments

    resolved_attachments = await asyncio.to_thread(resolve_attachments, attachment_ids)
    image_paths = list(resolved_attachments.get("image_paths") or [])
    attachment_context = build_attachment_context(resolved_attachments)

    # If the turn carries images and the selected chat model has no vision
    # capability, route it to the configured local vision model.
    if image_paths:
        from palimind.model_capabilities import infer_from_name

        if not infer_from_name(chat_model).supports_vision:
            vision_model = str(config.get("vision_model") or "llava")
            if vision_model:
                print(f"[chat] image turn: routing {chat_model!r} -> {vision_model!r}")
                chat_model = vision_model

    # ── @agent mention routing ────────────────────────────────────────
    # A mention routes the whole turn to that agent. It is recognized anywhere
    # in the message (not only at the start), so "summarise @researcher on X"
    # works, and the mention token is removed from the agent's input.
    mention = server._AGENT_MENTION_RE.search(q)
    if mention:
        candidate = mention.group(2).strip()
        if candidate:
            from palimind.agents.registry import get_registry
            from palimind.agents.service import agent_sse_stream

            defn = get_registry().get(candidate)
            if defn is not None and defn.enabled:
                agent_input = (q[: mention.start()] + q[mention.end() :]).strip()
                if attachment_context:
                    agent_input = f"{agent_input}\n\n{attachment_context}".strip()
                mention_session = await server._resolve_chat_session(root, session_id)
                entry.bind(
                    root, mention_session, mode="agent", mode_params={"agent_name": defn.name}
                )
                return await agent_sse_stream(
                    root,
                    defn.name,
                    agent_input or "Run your task.",
                    mention_session,
                    ollama_url,
                    chat_model,
                    working_root=root if not is_global_chat else None,
                    chat_style=True,
                    display_input=display_text,
                    attachments=resolved_attachments.get("attachments") or None,
                    reply_to=reply_to,
                )

    # Regenerating an answer keeps the old one as a sibling branch. The prompt
    # is already stored, so move the active leaf to it and skip the user append
    # below; the new answer then becomes another child of the same prompt.
    branch_regenerate = bool(regenerate_from) and chat_mode == "llm"

    async def regenerate_error(text: str):
        yield f"data: {json.dumps({'type': 'error', 'text': text})}\n\n"
        yield f"data: {json.dumps({'type': 'done'})}\n\n"

    if branch_regenerate:
        if not session_id:
            return StreamingResponse(
                regenerate_error("Cannot regenerate without a conversation."),
                media_type="text/event-stream",
            )
        from palimind.memory.session_store import clear_stopped_turn, set_session_active_leaf

        switched = await asyncio.to_thread(
            set_session_active_leaf, root, session_id, int(regenerate_from or 0)
        )
        if isinstance(switched, dict) and switched.get("error"):
            return StreamingResponse(
                regenerate_error(str(switched.get("error"))),
                media_type="text/event-stream",
            )
        # A regenerate skips the user append, which is what normally clears a
        # previous stop marker. Drop it so the new answer is not suppressed.
        await asyncio.to_thread(clear_stopped_turn, root, session_id)

    moe_sub_mode = (
        llm_sub_mode
        if (llm_sub_mode is not None and llm_sub_mode != "")
        else config.get("moe_sub_mode", "default")
    )
    long_term_limit = 0 if (chat_mode == "llm" and moe_sub_mode == "default") else 3
    # FlashAsk does not need an episodic-memory embedding before retrieval; the
    # short-term window is enough and this removes one model round-trip.
    if str(rag_mode or "").strip().lower() == "fast":
        long_term_limit = 0

    from palimind.memory.hierarchical import get_hierarchical_memory

    mem = await asyncio.to_thread(
        get_hierarchical_memory,
        root,
        session_id,
        q,
        ollama_url,
        embed_model,
        5,
        long_term_limit,
    )

    active_sess_id = mem["active_sess_id"]
    entry.bind(root, active_sess_id)
    history_to_send = mem["short_term"]
    if branch_regenerate and history_to_send and history_to_send[-1].get("role") == "user":
        # The regenerated prompt is the turn being answered; do not send it as
        # history as well as the current question.
        history_to_send = history_to_send[:-1]
    mid_term_summary = mem["mid_term_summary"]
    long_term_episodes = mem["long_term_episodes"]

    files_filter = None
    if files:
        files_filter = [f.strip() for f in files.split(",") if f.strip()]

    if chat_mode in ("document", "ask", "do"):
        from palimind.opencode.router import resolve_model

        resolved_model, resolved_url, model_note = await asyncio.to_thread(
            resolve_model, chat_model, ollama_url, fallback_model=chat_model
        )
        if model_note:
            print(f"[chat] {model_note}")

        if chat_mode == "do":
            from palimind.spaces.do_mode import do_mode_stream

            return await do_mode_stream(
                q,
                active_sess_id,
                history_to_send,
                mid_term_summary,
                resolved_url,
                resolved_model,
                root,
                display_text=display_text,
                scope=scope,
            )

        if (
            chat_mode in ("document", "ask")
            and str(rag_mode or "").strip().lower() == "fast"
            and not image_paths
        ):
            from palimind.ask.stream import flash_ask_stream

            # Token frames on the fast path are transient: the final answer is
            # persisted as one answer_final event instead of one row per token.
            entry.bind(root, active_sess_id, mode="ask_fast")
            return await flash_ask_stream(
                q,
                active_sess_id,
                history_to_send,
                mid_term_summary,
                resolved_url,
                resolved_model,
                root,
                files_filter=files_filter,
                attachment_context=attachment_context,
                display_text=display_text,
            )

        return await server.document_mode_stream(
            q,
            active_sess_id,
            history_to_send,
            mid_term_summary,
            files_filter,
            resolved_url,
            resolved_model,
            root,
            web_search,
            long_term_episodes=long_term_episodes,
            persona=persona,
            rerank=rerank,
            image_paths=image_paths,
            attachment_context=attachment_context,
            display_text=display_text,
            rag_mode=rag_mode,
            attachments=resolved_attachments.get("attachments") or None,
        )

    moe_sub_mode = (
        llm_sub_mode
        if (llm_sub_mode is not None and llm_sub_mode != "")
        else config.get("moe_sub_mode", "default")
    )
    if chat_mode == "llm" and moe_sub_mode == "moe":
        from palimind.opencode.router import resolve_model

        orchestrator_model = config.get("moe_orchestrator_model", "") or chat_model
        worker_model = config.get("moe_worker_model", "") or chat_model
        # resolve_model does blocking HTTP (up to several seconds when a
        # backend is down); keep it off the event loop.
        orchestrator_model, orch_url, orch_note = await asyncio.to_thread(
            resolve_model, orchestrator_model, ollama_url, fallback_model=chat_model
        )
        worker_model, work_url, work_note = await asyncio.to_thread(
            resolve_model, worker_model, ollama_url, fallback_model=chat_model
        )
        for note in (orch_note, work_note):
            if note:
                print(f"[chat] {note}")
        return await server.moe_mode_stream(
            q,
            active_sess_id,
            history_to_send,
            mid_term_summary,
            files_filter,
            ollama_url,
            chat_model,
            root,
            web_search,
            orchestrator_model=orchestrator_model,
            worker_model=worker_model,
            orchestrator_url=orch_url,
            worker_url=work_url,
            long_term_episodes=long_term_episodes,
            display_text=display_text,
            attachments=resolved_attachments.get("attachments") or None,
            attachment_context=attachment_context,
            image_paths=image_paths,
            save_user=not branch_regenerate,
            reply_to=reply_to,
        )

    if chat_mode == "llm" and moe_sub_mode == "deep_research":
        from palimind.opencode.router import resolve_model

        dr_model = config.get("deep_research_model", "") or chat_model
        dr_model, dr_url, dr_note = await asyncio.to_thread(
            resolve_model, dr_model, ollama_url, fallback_model=chat_model
        )
        if dr_note:
            print(f"[chat] {dr_note}")
        # Subagents use the cheaper light model unless explicitly overridden.
        dr_worker = (
            config.get("deep_research_worker_model", "")
            or config.get("light_model", "")
            or chat_model
        )
        dr_worker, dr_worker_url, dr_worker_note = await asyncio.to_thread(
            resolve_model, dr_worker, ollama_url, fallback_model=dr_model
        )
        if dr_worker_note:
            print(f"[chat] {dr_worker_note}")
        save_space_root = None
        try:
            from palimind import spaces as spaces_mod

            if save_space_id:
                save_space_root = spaces_mod.resolve_space(save_space_id)
            elif scope == "field":
                active_space = spaces_mod.get_space(spaces_mod.active_space_id())
                if active_space and active_space.get("auto_save_research"):
                    save_space_root = Path(str(active_space["root"]))
        except Exception:  # noqa: BLE001 - autosave is optional
            save_space_root = None
        return await server.deep_research_mode_stream(
            q,
            active_sess_id,
            history_to_send,
            mid_term_summary,
            files_filter,
            ollama_url,
            chat_model,
            root,
            web_search,
            orchestrator_model=dr_model,
            worker_model=dr_worker,
            orchestrator_url=dr_url,
            worker_url=dr_worker_url,
            long_term_episodes=long_term_episodes,
            display_text=display_text,
            save_space_root=save_space_root,
            attachments=resolved_attachments.get("attachments") or None,
            save_user=not branch_regenerate,
            reply_to=reply_to,
        )

    from palimind.opencode.router import resolve_model

    resolved_model, resolved_url, model_note = await asyncio.to_thread(
        resolve_model, chat_model, ollama_url, fallback_model=chat_model
    )
    if model_note:
        print(f"[chat] {model_note}")

    return await server.llm_mode_stream(
        q,
        active_sess_id,
        history_to_send,
        mid_term_summary,
        files_filter,
        resolved_url,
        resolved_model,
        root,
        web_search,
        long_term_episodes=long_term_episodes,
        persona=persona,
        image_paths=image_paths,
        attachment_context=attachment_context,
        display_text=display_text,
        attachments=resolved_attachments.get("attachments") or None,
        save_user=not branch_regenerate,
        reply_to=reply_to,
    )
