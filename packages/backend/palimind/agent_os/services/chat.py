"""Chat and run use-cases.

A message creates a run on one agent thread.  The run executes in the server's
event loop and reports progress on the Agent OS event stream; callers can wait
for it (tests, CLI) or return immediately (the UI).
"""

from __future__ import annotations

import asyncio
from typing import Any

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import ConflictError, NotFoundError, ValidationError
from palimind.agent_os.domain.models import (
    AgentStatus,
    Message,
    Run,
    Thread,
    ThreadKind,
)
from palimind.agent_os.engine.loop import AgentEngine, RunControl
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import run_manager
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import threads as thread_store


def _control(run: Run, thread: Thread, agent_id: str):
    return RunControl(run_id=run.id, thread_id=thread.id, agent_id=agent_id)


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


def send_message(
    agent_id: str,
    text: str,
    *,
    thread_id: str = "",
    wait: bool = False,
    engine: AgentEngine | None = None,
    attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    body = str(text or "").strip()
    if not body:
        raise ValidationError("Message text is required")
    agent = agent_service.get_agent(agent_id)
    if agent.archived_at:
        raise ValidationError("This agent is archived. Restore it before sending work.")
    if agent.hidden_at:
        raise ValidationError("This agent is hidden. Restore it before sending work.")
    if agent.status == AgentStatus.DISABLED:
        raise ValidationError("This agent is disabled. Enable it before sending work.")

    thread = thread_store.ensure_thread(agent_id, thread_id)
    if thread.agent_id != agent_id:
        raise ValidationError("That thread belongs to a different agent.")

    running = run_store.running_run(thread.id)
    if running is not None:
        raise ConflictError(
            "This agent is already working on this thread. Stop the run or start a new thread."
        )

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
    control = _control(run, thread, agent.id)
    engine = engine or AgentEngine()
    task = asyncio.create_task(_run(engine, agent, thread, run, body, control))
    run_manager.register(control, task)

    ev.publish_sync(ev.MESSAGE_CREATED, user_message.to_dict())

    if wait:
        # ``send_message`` is async; callers that need the finished run await
        # this helper instead of blocking the loop.
        return {"run": run, "thread": thread, "message": user_message, "task": task}
    return {
        "run_id": run.id,
        "run": run.to_dict(),
        "thread": thread.to_dict(),
        "message": user_message.to_dict(),
    }


async def _run(
    engine: AgentEngine,
    agent: Any,
    thread: Thread,
    run: Run,
    text: str,
    control: RunControl,
) -> None:
    try:
        from palimind.agent_os.services.failover import run_with_failover

        await run_with_failover(engine, agent, thread, run, text, control)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - engine already records run.failed
        pass


async def send_and_wait(
    agent_id: str,
    text: str,
    *,
    thread_id: str = "",
    engine: AgentEngine | None = None,
    attachments: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    result = send_message(
        agent_id,
        text,
        thread_id=thread_id,
        wait=True,
        engine=engine,
        attachments=attachments,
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
    "list_threads",
    "messages",
    "reset_for_tests",
    "send_and_wait",
    "send_message",
    "stop_run",
    "wait_for_run",
]
