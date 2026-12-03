from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable
from pathlib import Path
from typing import Any

from fastapi.responses import StreamingResponse

from palimind.agents.catalog import AgentDefinition
from palimind.agents.runtime import is_running, run_with_definition

__all__ = [
    "agent_sse",
    "agent_sse_stream",
    "is_running",
    "run_agent",
    "stream_agent",
]

# Interactive agent chats read like a person typing, not a report renderer.
CHAT_REPLY_STYLE = (
    "[CHAT STYLE]\n"
    "You are talking with a colleague in a chat, not writing a report.\n"
    "- One reply per turn. Default to 1-3 sentences. If the user asks for a "
    "report, document or other long deliverable, write it to your workspace "
    "and reply with a short summary plus where it is. Do not paste it into chat.\n"
    "- Speak in the first person, plainly and directly, like a person. No "
    'headings, no preamble, no restating the request, no "Here is...".\n'
    "- Do not narrate tool calls or describe your process; the interface "
    "already shows it. On a longer task you may call say once with a short "
    'progress note ("On it — checking the three filings."), then keep working.\n'
    "- Ask at most one question, and only when it truly blocks you.\n"
    "- Use a list only when the user asks for one. Otherwise write prose.\n"
    "- The final answer is one message. Do not split it into separate notes."
)

# Teammates talk to the user in chat and leave the long-form work in the log.
TEAM_CHAT_STYLE = (
    "[TEAM CHAT]\n"
    "You are a teammate in a shared chat. Anything the user sees should be "
    "short and human: one or two sentences, first person, no report voice. "
    "Use say for a brief progress note and post_to_team for an update the "
    "whole team should see. Your FINAL_ANSWER is your result for the manager, "
    "so make that complete and useful — it does not need to be chatty."
)


def chat_style_for(definition: Any, *, team: bool = False) -> str:
    """The chat style plus the agent's own manner, when it has one."""
    style = str(getattr(definition, "personality_style", "") or "").strip()
    base = TEAM_CHAT_STYLE if team else CHAT_REPLY_STYLE
    if not style:
        return base
    return (
        f"{base}\n"
        f"Your manner: {style}. Sound like a person with that manner, not a "
        "brand or a documentation page."
    )


def agent_sse(etype: str, payload: dict[str, Any]) -> str:
    """Serialize an agent reasoning-chain event as an SSE frame."""
    event = {"type": etype, **payload}
    return f"data: {json.dumps(event)}\n\n"


def _activity_label(tool: str) -> str:
    """A human phrase for the current tool, with no model call."""
    name = (tool or "").lower()
    if any(token in name for token in ("search", "web", "x_search", "arxiv", "news")):
        return "Searching the web"
    if any(token in name for token in ("fetch", "read_url", "page", "browser")):
        return "Reading a page"
    if any(token in name for token in ("write", "edit", "patch", "replace", "create")):
        return "Writing a file"
    if any(token in name for token in ("read", "list", "grep", "tree", "find")):
        return "Reading files"
    if any(token in name for token in ("shell", "python", "code", "run", "bash")):
        return "Running a command"
    if any(token in name for token in ("memory", "remember", "recall")):
        return "Checking memory"
    if any(token in name for token in ("ask", "question", "message", "agent")):
        return "Talking to a teammate"
    return "Working"


async def run_agent(
    defn: AgentDefinition,
    input: str,
    session_id: str = "",
    working_root: Path | None = None,
    emit: Callable[[str, dict], Awaitable[None]] | None = None,
    interactive: bool = True,
    resume_state: dict[str, Any] | None = None,
    resume_from_run_id: str = "",
    channel_id: str = "",
    task_id: str = "",
    extra_prompt: str = "",
) -> str:
    """Run an agent to completion, returning its final output.

    Unified entry point for callers that only need the result (scheduler,
    watcher, CLI): no event stream, just the output string.

    ``working_root`` is the calling knowledge base — the agent's tools are
    sandboxed to it. When omitted it falls back to the active field, and
    when neither is set the agent runs unsandboxed (legacy behaviour).

    ``emit(event_type, payload)`` is an optional async callback for the
    reasoning chain (agent:thought / tool_call / tool_result /
    waiting_for_human / completed).
    """
    from palimind.agents.events import publish_agents_changed

    await publish_agents_changed("run_started", agent_id=defn.id, agent_name=defn.name)
    try:
        return await run_with_definition(
            defn,
            input,
            session_id,
            emit=emit,
            calling_root=working_root,
            interactive=interactive,
            resume_state=resume_state,
            resume_from_run_id=resume_from_run_id,
            channel_id=channel_id,
            task_id=task_id,
            extra_prompt=extra_prompt,
        )
    finally:
        await publish_agents_changed("run_finished", agent_id=defn.id, agent_name=defn.name)


async def stream_agent(
    defn: AgentDefinition,
    input: str,
    session_id: str = "",
    working_root: Path | None = None,
    interactive: bool = True,
    resume_state: dict[str, Any] | None = None,
    resume_from_run_id: str = "",
    channel_id: str = "",
    task_id: str = "",
    extra_prompt: str = "",
) -> AsyncGenerator[dict[str, Any], None]:
    """Run an agent and stream reasoning-chain events as dicts.

    Yields ``{"type": ...}`` dicts: agent:thought / agent:tool_call /
    agent:tool_result / agent:waiting_for_human / agent:token /
    agent:completed / error. ``agent:token`` frames carry the final answer in
    chunks so the UI can render it progressively. The underlying run is
    registered in RunningAgents so it can be cancelled via
    POST /api/agents/{id}/cancel.

    ``working_root`` is the calling knowledge base the agent's tools are
    sandboxed to (defaults to the active field).
    """
    queue: asyncio.Queue = asyncio.Queue()

    async def emit_event(etype: str, payload: dict[str, Any]) -> None:
        await queue.put({"type": etype, **payload})

    task = asyncio.create_task(
        run_agent(
            defn,
            input,
            session_id,
            working_root=working_root,
            emit=emit_event,
            interactive=interactive,
            resume_state=resume_state,
            resume_from_run_id=resume_from_run_id,
            channel_id=channel_id,
            task_id=task_id,
            extra_prompt=extra_prompt,
        )
    )
    try:
        while True:
            if task.done():
                while not queue.empty():
                    yield queue.get_nowait()
                break
            try:
                ev = await asyncio.wait_for(queue.get(), timeout=0.2)
                yield ev
            except TimeoutError:
                continue
        try:
            await task
        except asyncio.CancelledError:
            yield {
                "type": "agent:completed",
                "output": "[Agent run cancelled]",
                "status": "cancelled",
            }
        except Exception as e:
            yield {"type": "error", "text": f"Agent run error: {e}"}
    finally:
        if not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass


async def agent_sse_stream(
    field_root: Path,
    agent_name: str,
    agent_input: str,
    session_id: str | None,
    ollama_url: str,
    chat_model: str,
    working_root: Path | None = None,
    prefix_mention: bool = True,
    chat_style: bool = False,
    display_input: str | None = None,
    reply_to: int | None = None,
    attachments: list[dict] | None = None,
) -> StreamingResponse:
    """Route an @agent-name chat invocation to an agent run.

    ``field_root`` is used for chat session storage; ``working_root`` is the
    knowledge base the agent's tools are sandboxed to (defaults to the active
    field when None).

    Streams the agent reasoning chain (agent:thought / tool_call /
    tool_result / waiting_for_human / agent:token / completed) as SSE,
    appends the user message and final output to the chat session, and ends
    with 'done'.
    """
    from palimind.agents.registry import get_registry

    defn = get_registry().get(agent_name)
    if defn is None:

        async def err_stream():
            yield agent_sse(
                "error",
                {"text": f"Agent '{agent_name}' not found. Create it in the Agents panel."},
            )
            yield agent_sse("done", {})

        return StreamingResponse(err_stream(), media_type="text/event-stream")

    if not defn.enabled:

        async def err_stream():
            yield agent_sse("error", {"text": f"Agent '{agent_name}' is disabled."})
            yield agent_sse("done", {})

        return StreamingResponse(err_stream(), media_type="text/event-stream")

    mode_params = {"agent_name": agent_name, "agent_id": defn.id}

    async def gen():
        from palimind.memory.session_store import append_message_to_session

        if session_id:
            visible_input = display_input or agent_input
            user_text = (
                f"@{agent_name} {visible_input}".strip() if prefix_mention else visible_input
            )
            await asyncio.to_thread(
                append_message_to_session,
                field_root,
                session_id,
                "user",
                user_text,
                mode="agent",
                mode_params=mode_params,
                extra={
                    **({"reply_to": int(reply_to)} if reply_to else {}),
                    **({"attachments": attachments} if attachments else {}),
                }
                or None,
            )

        yield agent_sse("reasoning", {"text": f"Running agent '{agent_name}'..."})
        yield agent_sse("agent:activity", {"label": "Thinking", "phase": "thinking"})

        full_text = ""
        suggestions: list[str] = []
        usage: dict = {}
        async for ev in stream_agent(
            defn,
            agent_input or "Run your task.",
            session_id or "",
            working_root=working_root,
            extra_prompt=chat_style_for(defn) if chat_style else "",
        ):
            etype = ev.get("type", "")
            payload = {k: v for k, v in ev.items() if k != "type"}
            if etype == "agent:tool_call":
                yield agent_sse(
                    "agent:activity",
                    {"label": _activity_label(str(payload.get("tool") or "")), "phase": "working"},
                )
            elif etype == "agent:waiting_for_human":
                yield agent_sse("agent:activity", {"label": "Waiting for you", "phase": "waiting"})
            yield agent_sse(etype, payload)
            if etype == "agent:message":
                # A progress note the agent chose to send. Persist it now so it
                # survives a reload, and let the live stream render it while
                # the run is still going.
                progress_text = str(payload.get("text") or "").strip()
                if session_id and progress_text:
                    await asyncio.to_thread(
                        append_message_to_session,
                        field_root,
                        session_id,
                        "system",
                        progress_text,
                        mode="agent",
                        mode_params=mode_params,
                        extra={"kind": "progress"},
                    )
            elif etype == "agent:completed":
                full_text = str(payload.get("output", ""))
                suggestions = [
                    str(item) for item in payload.get("suggestions") or [] if str(item).strip()
                ]
                usage = dict(payload.get("usage") or {})
            elif etype == "error":
                full_text = str(payload.get("text", ""))

        if session_id and full_text:
            await asyncio.to_thread(
                append_message_to_session,
                field_root,
                session_id,
                "system",
                full_text,
                mode="agent",
                mode_params=mode_params,
                extra={
                    **({"suggestions": suggestions} if suggestions else {}),
                    **({"usage": usage} if usage else {}),
                }
                or None,
            )

        yield agent_sse("agent:activity", {"label": "Done", "phase": "done"})
        yield agent_sse("done", {})

    return StreamingResponse(gen(), media_type="text/event-stream")
