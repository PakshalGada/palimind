"""Chat session endpoints: CRUD, branches, edits, search and reactions."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request

from palimind.memory.session_store import (
    add_new_session,
    delete_session,
    delete_session_message,
    load_sessions,
    rename_session,
    set_active_session_id,
    set_session_pinned,
    truncate_session_messages,
)

router = APIRouter(prefix="/api", tags=["sessions"])


def _server() -> Any:
    from palimind import api_server as server

    return server


async def _run_agent_and_record(agent_id: str, prompt: str, session_id: str) -> str:
    """Run an agent and record the exchange in its own chat history."""
    from palimind.agents.registry import get_registry
    from palimind.agents.service import run_agent as run_agent_service
    from palimind.memory.session_store import append_message_to_session

    server = _server()
    defn = await asyncio.to_thread(get_registry().get_by_id, agent_id)
    if defn is None:
        raise ValueError(f"Agent not found: {agent_id}")
    server._ensure_agent_sessions(agent_id)
    root = server._agent_chat_root(agent_id)
    data = await asyncio.to_thread(load_sessions, root)
    session_id_active = data.get("active_session_id")
    meta = {"agent_name": defn.name}
    if session_id_active:
        await asyncio.to_thread(
            append_message_to_session,
            root,
            session_id_active,
            "user",
            prompt,
            None,
            "agent",
            meta,
            None,
        )
    output = await run_agent_service(defn, prompt, session_id=session_id)
    if session_id_active:
        await asyncio.to_thread(
            append_message_to_session,
            root,
            session_id_active,
            "system",
            output,
            None,
            "agent",
            meta,
            None,
        )
    return output


@router.get("/sessions")
async def get_sessions(scope: str = "field"):
    server = _server()
    root = server._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    if scope.startswith("agent:"):
        await asyncio.to_thread(server._ensure_agent_sessions, scope.split(":", 1)[1].strip())
    sessions_data = await asyncio.to_thread(load_sessions, root)
    return sessions_data


@router.post("/sessions/new")
async def create_session(req: Request, scope: str = "field"):
    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    name = data.get("name", "New Session")
    sessions_data = await asyncio.to_thread(add_new_session, root, name)
    return sessions_data


@router.post("/sessions/set_active")
async def set_active_session(req: Request, scope: str = "field"):
    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    session_id = data.get("session_id")
    if not session_id:
        return {"error": "session_id is required"}
    sessions_data = await asyncio.to_thread(set_active_session_id, root, session_id)
    return sessions_data


@router.post("/sessions/remove")
async def remove_session(req: Request, scope: str = "field"):
    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    session_id = data.get("session_id")
    if not session_id:
        return {"error": "session_id is required"}
    sessions_data = await asyncio.to_thread(delete_session, root, session_id)
    from palimind.chat_audit import append_chat_audit

    append_chat_audit("chat.delete_session", session_id=session_id, scope=scope)
    return sessions_data


@router.post("/sessions/rename")
async def rename_session_endpoint(req: Request, scope: str = "field"):
    """Rename a chat session (sidebar context menu → "Rename")."""
    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    session_id = data.get("session_id")
    if not session_id:
        return {"error": "session_id is required"}
    name = str(data.get("name") or "").strip()
    if not name:
        return {"error": "name is required"}
    return await asyncio.to_thread(rename_session, root, session_id, name)


@router.post("/sessions/pin")
async def pin_session_endpoint(req: Request, scope: str = "field"):
    """Pin or unpin a chat session (pinned chats stay at the top)."""
    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    session_id = data.get("session_id")
    if not session_id:
        return {"error": "session_id is required"}
    pinned = bool(data.get("pinned"))
    return await asyncio.to_thread(set_session_pinned, root, session_id, pinned)


@router.post("/sessions/truncate")
async def truncate_session(req: Request, scope: str = "field"):
    """Keep only the first ``keep_count`` messages (for regenerate/edit)."""
    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    session_id = data.get("session_id")
    if not session_id:
        return {"error": "session_id is required"}
    try:
        keep_count = int(data.get("keep_count", 0))
    except (TypeError, ValueError):
        return {"error": "keep_count must be an integer"}
    sessions_data = await asyncio.to_thread(truncate_session_messages, root, session_id, keep_count)
    return sessions_data


@router.post("/sessions/delete_message")
async def delete_message(req: Request, scope: str = "field"):
    """Delete a single message by index from a session."""
    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    session_id = data.get("session_id")
    if not session_id:
        return {"error": "session_id is required"}
    try:
        index = int(data.get("index", -1))
    except (TypeError, ValueError):
        return {"error": "index must be an integer"}
    sessions_data = await asyncio.to_thread(delete_session_message, root, session_id, index)
    return sessions_data


@router.post("/sessions/message/fork")
async def fork_message_endpoint(req: Request, scope: str = "field"):
    """Arm a branch at ``message_id``; the next user turn starts the branch.

    ``cancel: true`` disarms a pending fork instead.
    """
    from palimind.memory import session_store

    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    session_id = str(data.get("session_id") or "")
    if not session_id:
        return {"error": "session_id is required"}
    if data.get("cancel"):
        await asyncio.to_thread(session_store.clear_fork, root, session_id)
        return load_sessions(root)
    message_id = data.get("message_id")
    if message_id is None:
        return {"error": "message_id is required"}
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return {"error": "message_id must be an integer"}
    result = await asyncio.to_thread(session_store.fork_session_message, root, session_id, mid)
    if isinstance(result, dict) and result.get("error"):
        return result
    return result


@router.post("/sessions/message/branch")
async def switch_branch_endpoint(req: Request, scope: str = "field"):
    """Show the branch ending at ``message_id`` as the active transcript."""
    from palimind.memory import session_store

    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    session_id = str(data.get("session_id") or "")
    message_id = data.get("message_id")
    if not session_id or message_id is None:
        return {"error": "session_id and message_id are required"}
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return {"error": "message_id must be an integer"}
    result = await asyncio.to_thread(session_store.set_session_active_leaf, root, session_id, mid)
    if isinstance(result, dict) and result.get("error"):
        return result
    return result


@router.get("/search/sessions")
async def search_sessions(q: str = "", scope: str = "chat", limit: int = 30):
    """Full-text search over session message content (⌘P history search).

    ``scope`` picks the store: the global chat history (default), an agent's
    conversations or a project's. Results point at the exact message so the
    palette can jump straight to it.
    """
    from palimind.memory import session_store

    query = str(q or "").strip()
    if not query:
        return {"query": query, "results": []}
    root = _server()._chat_root(scope)
    if root is None:
        return {"query": query, "results": []}
    limit = max(1, min(int(limit), 100))
    results = await asyncio.to_thread(session_store.search_messages, root, query, limit)
    return {"query": query, "results": results}


@router.post("/sessions/message/edit")
async def edit_session_message(req: Request, scope: str = "field"):
    """Edit one message by id. ``resend`` truncates the messages after it."""
    from palimind.memory import session_store

    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    session_id = str(data.get("session_id") or "")
    message_id = data.get("message_id")
    if not session_id or message_id is None:
        return {"error": "session_id and message_id are required"}
    content = data.get("content")
    if content is None:
        return {"error": "content is required"}
    trimmed = str(content).strip()
    if not trimmed:
        return {"error": "Message cannot be empty."}
    try:
        message = await asyncio.to_thread(
            session_store.update_session_message,
            root,
            session_id,
            int(message_id),
            content=trimmed,
            edited=True,
            meta={"edited_at": __import__("time").time()},
        )
        if data.get("resend"):
            await asyncio.to_thread(
                session_store.truncate_after_message, root, session_id, int(message_id)
            )
    except (TypeError, ValueError):
        return {"error": "message_id must be an integer"}
    if message is None:
        return {"error": "Message not found"}
    sessions_data = await asyncio.to_thread(load_sessions, root)
    return {**sessions_data, "message": message}


@router.post("/sessions/message/delete")
async def delete_session_message_by_id(req: Request, scope: str = "field"):
    """Soft-delete one message by id so the transcript keeps its shape."""
    from palimind.memory import session_store

    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    session_id = str(data.get("session_id") or "")
    message_id = data.get("message_id")
    if not session_id or message_id is None:
        return {"error": "session_id and message_id are required"}
    try:
        message = await asyncio.to_thread(
            session_store.update_session_message,
            root,
            session_id,
            int(message_id),
            deleted=True,
        )
    except (TypeError, ValueError):
        return {"error": "message_id must be an integer"}
    if message is None:
        return {"error": "Message not found"}
    sessions_data = await asyncio.to_thread(load_sessions, root)
    return {**sessions_data, "message": message}


@router.post("/sessions/message/prepare_regenerate")
async def prepare_regenerate(req: Request, scope: str = "field"):
    """Drop the answer after the selected user message and return its text."""
    from palimind.memory import session_store

    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    session_id = str(data.get("session_id") or "")
    message_id = data.get("message_id")
    if not session_id or message_id is None:
        return {"error": "session_id and message_id are required"}
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return {"error": "message_id must be an integer"}
    session = await asyncio.to_thread(session_store.load_session_by_id, root, session_id)
    if not session:
        return {"error": "Session not found"}
    target = next((m for m in session.get("messages", []) if int(m.get("id", -1)) == mid), None)
    if target is None:
        return {"error": "Message not found"}
    # The selected message may be the user's prompt or its answer. Regenerate
    # from the nearest user message at or before the selection.
    start = None
    for index, message in enumerate(session.get("messages", [])):
        if int(message.get("id", -1)) == mid:
            start = index
            break
    if start is None:
        return {"error": "Message not found"}
    while start > 0 and session["messages"][start].get("role") != "user":
        start -= 1
    user = session["messages"][start]
    if user.get("role") != "user":
        return {"error": "No prompt found to regenerate from"}
    await asyncio.to_thread(session_store.truncate_session_messages, root, session_id, start)
    sessions_data = await asyncio.to_thread(load_sessions, root)
    return {**sessions_data, "input": str(user.get("content") or ""), "message_id": user["id"]}


@router.get("/sessions/message/reactions")
async def list_message_reactions(session_id: str = "", message_id: int = 0):
    if not session_id or not message_id:
        return {"reactions": []}
    from palimind.agents import mailbox

    reactions = await asyncio.to_thread(
        mailbox.list_reactions, f"session:{session_id}:{message_id}"
    )
    return {"reactions": reactions}


@router.post("/sessions/message/reactions")
async def toggle_message_reaction(req: Request):
    from palimind.agents import mailbox

    data = await req.json()
    session_id = str(data.get("session_id") or "")
    message_id = data.get("message_id")
    emoji = str(data.get("emoji") or "").strip()
    actor = str(data.get("actor") or "user")
    if not session_id or message_id is None or not emoji:
        return {"error": "session_id, message_id and emoji are required"}
    try:
        mid = int(message_id)
    except (TypeError, ValueError):
        return {"error": "message_id must be an integer"}
    key = f"session:{session_id}:{mid}"
    existing = await asyncio.to_thread(mailbox.list_reactions, key)
    match = next(
        (r for r in existing if r.get("emoji") == emoji and r.get("actor_id") == actor),
        None,
    )
    if match:
        await asyncio.to_thread(mailbox.unreact, key, emoji, actor_kind="user", actor_id=actor)
        return {"reactions": await asyncio.to_thread(mailbox.list_reactions, key)}
    await asyncio.to_thread(mailbox.react, key, emoji, actor_kind="user", actor_id=actor)
    return {"reactions": await asyncio.to_thread(mailbox.list_reactions, key)}


@router.post("/sessions/message/read")
async def mark_session_read(req: Request, scope: str = "field"):
    from palimind.memory import session_store

    root = _server()._chat_root(scope)
    if root is None:
        return {"error": "No active knowledge base"}
    data = await req.json()
    session_id = str(data.get("session_id") or "")
    message_id = data.get("message_id")
    if not session_id or message_id is None:
        return {"error": "session_id and message_id are required"}
    sessions_data = await asyncio.to_thread(
        session_store.set_last_read_message, root, session_id, int(message_id)
    )
    return sessions_data
