"""Ephemeral side questions grounded in an agent's recent chat.

The exchange is not written to the thread and cannot call tools.  It mirrors
OpenBot's side question: a teammate asks the agent something quick without
polluting the main transcript or starting a real task.
"""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain.errors import ConflictError, NotFoundError, ValidationError
from palimind.agent_os.engine.provider import ProviderError, get_provider
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import threads as thread_store


def _profile(agent: Any) -> str:
    lines = [
        f"You are {agent.label}, {agent.role or 'a local teammate'} in PaliMind.",
        "Answer one short question from a teammate using only the context below.",
        "Do not use tools, do not start work, and do not invent facts.",
    ]
    if agent.description:
        lines.append(f"Purpose: {agent.description}")
    if agent.charter.instructions:
        lines.append(f"Instructions: {agent.charter.instructions.strip()}")
    return "\n".join(lines)


async def ask(
    agent_id: str,
    question: str,
    *,
    earlier: list[dict[str, Any]] | None = None,
    provider_factory: Any | None = None,
) -> dict[str, Any]:
    agent = agent_store.get_agent(agent_id)
    if agent is None:
        raise NotFoundError(f"Agent not found: {agent_id}")
    if agent.archived_at:
        raise ValidationError("This agent is archived.")
    if agent.hidden_at:
        raise ValidationError("This agent is hidden.")
    text = str(question or "").strip()
    if not text:
        raise ValidationError("Question text is required")

    thread = thread_store.latest_thread(agent.id)
    if thread is not None and run_store.running_run(thread.id) is not None:
        raise ConflictError("This agent is busy; ask again when the turn ends.")
    history = thread_store.list_messages(thread.id, limit=20) if thread is not None else []

    pairs: list[dict[str, Any]] = []
    for item in (earlier or [])[:20]:
        if not isinstance(item, dict):
            continue
        q = str(item.get("question") or "").strip()
        a = str(item.get("answer") or "").strip()
        if q and a:
            pairs.append({"question": q[:2000], "answer": a[:8000]})

    context: list[str] = []
    for message in history:
        content = str(message.content or "").strip()
        if not content:
            continue
        context.append(f"{message.role}: {content[:1500]}")
    if pairs:
        context.append("[Earlier side questions]")
        context.extend(f"Q: {pair['question']}\nA: {pair['answer']}" for pair in pairs)
    if context:
        text = "Recent chat:\n" + "\n".join(context) + f"\n\nQuestion: {text}"

    factory = provider_factory or get_provider
    provider = factory(str(agent.model.provider or "ollama"))
    if provider is None:
        raise ValidationError(f"Provider '{agent.model.provider}' is not available.")
    messages = [
        {"role": "system", "content": _profile(agent)},
        {"role": "user", "content": text},
    ]
    answer = ""
    try:
        session_id = await provider.start_session(
            f"side:{agent.id}",
            model=agent.model.model,
            system_prompt=_profile(agent),
            tools=[],
        )
        chunks: list[str] = []
        async for event in provider.send_turn(
            session_id,
            messages,
            model=agent.model.model,
            effort=agent.model.effort,
            tools=[],
        ):
            if event.type == "message_delta":
                chunks.append(str(event.payload.get("text") or ""))
            elif event.type == "message":
                value = str(event.payload.get("text") or event.payload.get("content") or "")
                if value:
                    chunks = [value]
            elif event.type == "error":
                raise ProviderError(str(event.payload.get("message") or "provider error"))
        answer = "".join(chunks).strip()
    finally:
        try:
            if provider.id in ("fake", "ollama", "opencode"):
                await provider.close()
        except Exception:  # noqa: BLE001 - close is best effort
            pass
    return {"agent_id": agent.id, "question": str(question), "answer": answer}


__all__ = ["ask"]
