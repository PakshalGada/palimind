"""Chat and run use-cases.

A message creates a run on one agent thread.  The run executes in the server's
event loop and reports progress on the Agent OS event stream; callers can wait
for it (tests, CLI) or return immediately (the UI).
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Any

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import ConflictError, NotFoundError, ValidationError
from palimind.agent_os.domain.models import (
    Agent,
    AgentStatus,
    Message,
    Run,
    Thread,
    ThreadKind,
)
from palimind.agent_os.engine.loop import AgentEngine, RunControl
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import run_manager
from palimind.agent_os.store import deliveries as delivery_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import threads as thread_store


def _control(run: Run, thread: Thread, agent_id: str):
    return RunControl(run_id=run.id, thread_id=thread.id, agent_id=agent_id)


def _workspace_attachments(
    agent: Agent, attachments: list[dict[str, Any]] | None
) -> list[dict[str, Any]]:
    """Copy uploaded chat attachments into the agent's workspace.

    The engine passes attachments to the model as workspace paths, and its
    file tools are sandboxed to the workspace.  Without this copy an uploaded
    file would be referenced by an unreachable temp path, so the agent could
    not read what the user attached.
    """
    if not attachments:
        return []
    from palimind.agent_os.engine.tools import workspace_root
    from palimind.uploads import get_upload

    inbox = workspace_root(agent) / "inbox"
    normalised: list[dict[str, Any]] = []
    for item in attachments:
        if not isinstance(item, dict):
            continue
        data = dict(item)
        upload_id = str(data.get("id") or data.get("upload_id") or "").strip()
        if upload_id:
            meta = get_upload(upload_id)
            source = Path(str(meta.get("path") or "")) if meta else None
            if source is not None and source.is_file():
                name = Path(str(meta.get("name") or source.name)).name
                target = inbox / f"{upload_id[:8]}-{name}"
                try:
                    if not target.exists():
                        inbox.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(source, target)
                    data.update(
                        {
                            "name": name,
                            "path": str(target),
                            "size": meta.get("size"),
                            "mime": meta.get("mime") or "",
                            "kind": meta.get("kind") or "file",
                        }
                    )
                except OSError:
                    pass
        normalised.append(data)
    return normalised


def list_threads(agent_id: str, *, limit: int = 50) -> list[Thread]:
    agent_service.get_agent(agent_id)
    return thread_store.list_threads(agent_id, limit=limit)


def create_thread(agent_id: str, *, title: str = "", kind: str = "chat") -> Thread:
    agent_service.get_agent(agent_id)
    return thread_store.create_thread(agent_id, title=title, kind=ThreadKind(str(kind)))


def get_thread(thread_id: str) -> Thread:
    thread = thread_store.get_thread(thread_id)
    if thread is None:
        raise NotFoundError(f"Thread not found: {thread_id}")
    return thread


def messages(thread_id: str, *, limit: int = 200, before: str = "") -> list[Message]:
    get_thread(thread_id)
    return thread_store.list_messages(thread_id, limit=limit, before=before)


def message(thread_id: str, message_id: str) -> Message:
    get_thread(thread_id)
    found = thread_store.get_message(message_id)
    if found is None or str(found.thread_id) != str(thread_id):
        raise NotFoundError(f"Message not found: {message_id}")
    return found


def reaction_summary(item: Message) -> list[dict[str, Any]]:
    """Aggregate raw reactions by emoji while preserving first-seen order."""
    groups: dict[str, dict[str, Any]] = {}
    for raw in item.reactions:
        if not isinstance(raw, dict):
            continue
        emoji = str(raw.get("emoji") or "")
        if not emoji:
            continue
        group = groups.setdefault(emoji, {"emoji": emoji, "count": 0, "actors": []})
        group["count"] += 1
        group["actors"].append(
            {
                "kind": str(raw.get("actor_kind") or "user"),
                "id": str(raw.get("actor_id") or ""),
            }
        )
    return list(groups.values())


def _reaction_payload(item: Message) -> dict[str, Any]:
    return {
        "message": item.to_dict(),
        "reactions": reaction_summary(item),
    }


def react(
    thread_id: str,
    message_id: str,
    emoji: str,
    *,
    actor_kind: str = "user",
    actor_id: str = "",
) -> dict[str, Any]:
    message(thread_id, message_id)
    try:
        updated = thread_store.react_to_message(
            message_id, emoji, actor_kind=actor_kind, actor_id=actor_id
        )
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    if updated is None:
        raise NotFoundError(f"Message not found: {message_id}")
    payload = _reaction_payload(updated)
    ev.publish_sync(
        ev.MESSAGE_REACTED,
        {
            "thread_id": thread_id,
            "message_id": message_id,
            **payload,
        },
    )
    return payload


def unreact(
    thread_id: str,
    message_id: str,
    emoji: str,
    *,
    actor_kind: str = "user",
    actor_id: str = "",
) -> dict[str, Any]:
    message(thread_id, message_id)
    try:
        updated = thread_store.remove_reaction(
            message_id, emoji, actor_kind=actor_kind, actor_id=actor_id
        )
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    if updated is None:
        raise NotFoundError(f"Message not found: {message_id}")
    payload = _reaction_payload(updated)
    ev.publish_sync(
        ev.MESSAGE_REACTED,
        {
            "thread_id": thread_id,
            "message_id": message_id,
            **payload,
        },
    )
    return payload


def send_message(
    agent_id: str,
    text: str,
    *,
    thread_id: str = "",
    wait: bool = False,
    engine: AgentEngine | None = None,
    attachments: list[dict[str, Any]] | None = None,
    client_message_id: str = "",
    delivery: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body = str(text or "").strip()
    if not body:
        raise ValidationError("Message text is required")
    agent = agent_service.get_agent(agent_id)

    if client_message_id and delivery is None:
        key = delivery_store.key_for(agent.id, client_message_id)
        existing = delivery_store.get_by_key(key)
        if existing is not None and existing.get("run_id"):
            run = run_store.get_run(str(existing["run_id"]))
            thread = thread_store.get_thread(
                str(existing.get("thread_id") or "")
            ) or thread_store.ensure_thread(agent_id, kind=ThreadKind.CHAT)
            message = thread_store.get_message(str(existing.get("message_id") or ""))
            return {
                "run": run,
                "run_id": existing.get("run_id"),
                "thread": thread,
                "message": message,
                "delivery": existing,
                "duplicate": True,
            }

    attachments = _workspace_attachments(agent, attachments)

    held = ""
    if agent.archived_at:
        held = "archived"
    elif agent.hidden_at:
        held = "hidden"
    elif agent.status == AgentStatus.DISABLED:
        held = "disabled"
    if held:
        delivery_store.create(
            agent.id,
            text=body,
            thread_id=thread_id,
            client_message_id=client_message_id or "",
            attachments=attachments,
            status="queued",
            hold_reason=held,
        )
        raise ValidationError(f"This agent is {held}. Restore or enable it before sending work.")

    thread = thread_store.ensure_thread(agent_id, thread_id, kind=ThreadKind.CHAT)
    if thread.agent_id != agent_id:
        raise ValidationError("That thread belongs to a different agent.")

    running = run_store.running_run(thread.id)
    if running is not None:
        delivery_store.create(
            agent.id,
            text=body,
            thread_id=thread.id,
            client_message_id=client_message_id or "",
            attachments=attachments,
            status="queued",
            hold_reason="agent-busy",
        )
        raise ConflictError(
            "This agent is already working on this thread. Stop the run or start a new thread."
        )

    if delivery is None:
        delivery = delivery_store.create(
            agent.id,
            text=body,
            thread_id=thread.id,
            client_message_id=client_message_id or "",
            attachments=attachments,
        )
    else:
        delivery = delivery_store.update(delivery["id"], thread_id=thread.id) or delivery

    user_message = Message(
        id=ids.message_id(),
        thread_id=thread.id,
        author_kind="user",
        author_id="user",
        role="user",
        content=body,
        attachments=[dict(item) for item in (attachments or []) if isinstance(item, dict)],
    )
    thread_store.append_message(user_message)
    if not thread.title:
        thread_store.touch_thread(thread.id, title=body[:70])
        thread.title = body[:70]

    run = run_store.create_run(
        agent.id,
        thread_id=thread.id,
        input=body,
        provider=agent.model.provider,
        model=agent.model.model,
    )
    delivery_store.mark_running(delivery["id"], run_id=run.id, message_id=user_message.id)
    control = _control(run, thread, agent.id)
    engine = engine or AgentEngine()
    task = asyncio.create_task(_run(engine, agent, thread, run, body, control, delivery["id"]))
    run_manager.register(control, task)

    ev.publish_sync(ev.MESSAGE_CREATED, user_message.to_dict())

    if wait:
        # ``send_message`` is async; callers that need the finished run await
        # this helper instead of blocking the loop.
        return {
            "run": run,
            "thread": thread,
            "message": user_message,
            "task": task,
            "delivery": delivery_store.get(delivery["id"]),
        }
    return {
        "run_id": run.id,
        "run": run.to_dict(),
        "thread": thread.to_dict(),
        "message": user_message.to_dict(),
        "delivery": delivery_store.get(delivery["id"]),
    }


def _mailbox_notice(delivery_id: str) -> None:
    if not delivery_id:
        return
    try:
        from palimind.agent_os.services import mailbox

        mailbox.on_delivery_terminal(delivery_id)
    except Exception:  # noqa: BLE001 - batching must not break the run
        pass


async def _run(
    engine: AgentEngine,
    agent: Any,
    thread: Thread,
    run: Run,
    text: str,
    control: RunControl,
    delivery_id: str = "",
) -> None:
    try:
        from palimind.agent_os.services.failover import run_with_failover

        await run_with_failover(engine, agent, thread, run, text, control)
    except asyncio.CancelledError:
        if delivery_id:
            delivery_store.mark_terminal(delivery_id, "cancelled", error="Cancelled")
            _mailbox_notice(delivery_id)
        raise
    except Exception as exc:  # noqa: BLE001 - engine already records run.failed
        if delivery_id:
            delivery_store.mark_terminal(delivery_id, "failed", error=str(exc))
            _mailbox_notice(delivery_id)
    else:
        final = run_store.get_run(run.id) or run
        if delivery_id:
            status = str(getattr(final.status, "value", final.status))
            delivery_store.mark_terminal(
                delivery_id,
                "completed" if status == "completed" else status,
                answer=final.output or "",
                error=final.error or "",
                run_id=final.id,
            )
            _mailbox_notice(delivery_id)


async def send_and_wait(
    agent_id: str,
    text: str,
    *,
    thread_id: str = "",
    engine: AgentEngine | None = None,
    attachments: list[dict[str, Any]] | None = None,
    client_message_id: str = "",
) -> dict[str, Any]:
    result = send_message(
        agent_id,
        text,
        thread_id=thread_id,
        wait=True,
        engine=engine,
        attachments=attachments,
        client_message_id=client_message_id,
    )
    task = result.get("task")
    if isinstance(task, asyncio.Task):
        await task
    run = run_store.get_run(str(result["run"].id)) or result["run"]
    return {
        "run": run,
        "thread": result["thread"],
        "message": result["message"],
        "messages": messages(thread_id=result["thread"].id),
    }


def list_deliveries(
    agent_id: str = "", *, status: str = "", thread_id: str = "", limit: int = 100
) -> list[dict[str, Any]]:
    return delivery_store.list_deliveries(agent_id, status=status, thread_id=thread_id, limit=limit)


def retry_delivery(delivery_id: str, *, engine: AgentEngine | None = None) -> dict[str, Any]:
    delivery = delivery_store.get(delivery_id)
    if delivery is None:
        raise NotFoundError(f"Delivery not found: {delivery_id}")
    delivery = delivery_store.prepare_retry(delivery_id) or delivery
    return send_message(
        str(delivery["agent_id"]),
        str(delivery.get("text") or ""),
        thread_id=str(delivery.get("thread_id") or ""),
        wait=True,
        engine=engine,
        delivery=delivery,
    )


async def retry_delivery_and_wait(
    delivery_id: str, *, engine: AgentEngine | None = None
) -> dict[str, Any]:
    result = retry_delivery(delivery_id, engine=engine)
    task = result.get("task")
    if isinstance(task, asyncio.Task):
        await task
    run = run_store.get_run(str(result["run"].id)) or result["run"]
    return {
        "run": run,
        "thread": result["thread"],
        "message": result["message"],
        "delivery": delivery_store.get(delivery_id),
        "messages": messages(thread_id=result["thread"].id),
    }


def stop_run(run_id: str) -> Run:
    return run_manager.stop(run_id)


async def wait_for_run(run_id: str, timeout: float = 60.0) -> Run:
    """Await the background task for a run (tests, CLI)."""
    return await run_manager.wait(run_id, timeout=timeout)


def active_runs() -> int:
    return run_manager.active_runs()


def reset_for_tests() -> None:
    run_manager.reset_for_tests()


__all__ = [
    "active_runs",
    "create_thread",
    "get_thread",
    "list_deliveries",
    "list_threads",
    "retry_delivery",
    "retry_delivery_and_wait",
    "messages",
    "reset_for_tests",
    "send_and_wait",
    "send_message",
    "stop_run",
    "wait_for_run",
]
