"""Human decisions: approvals, questions, takeover requests and outcomes.

Reviews are the single inbox item.  A tool that needs permission creates an
approval review; the run moves to ``waiting`` and the engine awaits the
decision on an event.  Resolving the review wakes the run.
"""

from __future__ import annotations

import asyncio
import os
import re
from typing import Any

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain.errors import RunCancelled, ValidationError
from palimind.agent_os.domain.models import (
    Agent,
    MemoryType,
    Review,
    ReviewKind,
    ReviewStatus,
    Run,
    Thread,
)
from palimind.agent_os.engine.tools import ToolDecision
from palimind.agent_os.services import read_models
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import memory as memory_store
from palimind.agent_os.store import reviews as review_store
from palimind.agent_os.store import runs as run_store

_SECRET_KEY = re.compile(r"(secret|token|password|passwd|api[_-]?key|authorization|cookie)", re.I)
_waiters: dict[str, tuple[asyncio.Event, asyncio.AbstractEventLoop]] = {}


def _redact(value: Any, *, depth: int = 0) -> Any:
    if depth > 4:
        return "…"
    if isinstance(value, dict):
        return {
            str(key): ("***" if _SECRET_KEY.search(str(key)) else _redact(item, depth=depth + 1))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item, depth=depth + 1) for item in value[:40]]
    if isinstance(value, str):
        return value if len(value) <= 500 else value[:500] + "…"
    return value


def summarize_action(tool: str, args: dict[str, Any]) -> str:
    name = str(tool or "tool").lower()
    if "shell" in name or "python" in name:
        command = args.get("command") or args.get("code") or args.get("script") or "a command"
        return f"Run `{str(command).strip()[:120]}`"
    if "write" in name or "edit" in name or "patch" in name or "replace" in name:
        return f"Write {args.get('path') or args.get('file') or 'a file'}"
    if "delete" in name or "remove" in name:
        return f"Delete {args.get('path') or args.get('file') or 'files'}"
    if "send" in name or "email" in name or "message" in name:
        to = args.get("to") or args.get("recipient") or args.get("recipients") or ""
        count = len(to) if isinstance(to, (list, tuple)) else (1 if to else 0)
        target = str(to[0]) if isinstance(to, (list, tuple)) and to else str(to or "the recipient")
        return f"Send {count or 1} message(s) to {target}"
    if "desktop" in name or "browser" in name:
        return f"Control the desk: {args.get('action') or args.get('command') or 'interact'}"
    return f"Run {tool}"


def _publish(event_type: str, data: dict[str, Any]) -> None:
    try:
        ev.publish_sync(event_type, data)
    except Exception:  # noqa: BLE001 - the persisted row is the source of truth
        pass


def _notify(review_id: str) -> None:
    entry = _waiters.pop(review_id, None)
    if entry is None:
        return
    event, loop = entry
    try:
        current = asyncio.get_running_loop()
    except RuntimeError:
        current = None
    if current is loop:
        event.set()
    elif loop.is_running():
        # The API resolves reviews from a worker thread; asyncio.Event is not
        # thread-safe, so hop back onto the engine's loop.
        loop.call_soon_threadsafe(event.set)
    else:
        event.set()


def create_approval(
    agent: Agent,
    run: Run,
    thread: Thread,
    *,
    tool: str,
    arguments: dict[str, Any],
    decision: ToolDecision,
) -> Review:
    summary = summarize_action(tool, arguments)
    review = review_store.new_review(
        run.id,
        kind=ReviewKind.APPROVAL,
        title=f"Approve: {summary}",
        summary=decision.reason,
        evidence={
            "tool": tool,
            "args": _redact(arguments),
            "action_class": decision.action_class.value,
            "decision": decision.decision.value,
            "resource": decision.resource,
            "reason": decision.reason,
            "summary": summary,
            "agent_id": agent.id,
            "thread_id": thread.id,
        },
    )
    review_store.create_review(review)
    view = read_models.review_view(review)
    _publish(ev.REVIEW_CREATED, view)
    _publish(
        ev.APPROVAL_REQUESTED,
        {
            "review_id": review.id,
            "run_id": run.id,
            "thread_id": thread.id,
            "agent_id": agent.id,
            "action_class": decision.action_class.value,
            "resource": decision.resource,
            "summary": summary,
            "scope": "task",
        },
    )
    return review


def create_question(
    agent: Agent,
    run: Run,
    thread: Thread,
    *,
    question: str,
    options: list[str] | None = None,
) -> Review:
    review = review_store.new_review(
        run.id,
        kind=ReviewKind.QUESTION,
        title="Question from agent",
        summary=question,
        evidence={
            "question": question,
            "options": [str(item) for item in (options or [])][:8],
            "tool": "ask_user",
            "agent_id": agent.id,
            "thread_id": thread.id,
        },
    )
    review_store.create_review(review)
    view = read_models.review_view(review)
    _publish(ev.REVIEW_CREATED, view)
    _publish(
        ev.QUESTION_ASKED,
        {
            "review_id": review.id,
            "run_id": run.id,
            "thread_id": thread.id,
            "agent_id": agent.id,
            "question": question,
            "options": list(options or [])[:8],
        },
    )
    return review


def create_outcome(
    agent: Agent,
    run: Run,
    thread: Thread,
    *,
    task: Any = None,
) -> Review:
    task_title = str(getattr(task, "title", "") or (run.input or "Completed work"))
    output = str(run.output or "")
    summary = output.strip().splitlines()[0][:180] if output.strip() else "Completed"
    review = review_store.new_review(
        run.id,
        kind=ReviewKind.OUTCOME,
        title=f"Review: {task_title[:120]}",
        summary=summary,
        evidence={
            "task_id": str(getattr(task, "id", "") or run.task_id),
            "goal_id": str(getattr(task, "goal_id", "") or ""),
            "task_title": task_title,
            "output": output[:4000],
            "artifacts": list(run.artifacts),
            "summary": summary,
            "agent_id": agent.id,
            "thread_id": thread.id,
            "needs_review": True,
        },
    )
    review_store.create_review(review)
    view = read_models.review_view(review)
    _publish(ev.REVIEW_CREATED, view)
    _publish(
        ev.WORK_CHANGED,
        {"scope": "review", "id": review.id, "kind": ReviewKind.OUTCOME.value},
    )
    return review


def create_takeover(
    agent: Agent,
    run: Run,
    thread: Thread,
    *,
    summary: str,
    target: str = "",
) -> Review:
    review = review_store.new_review(
        run.id,
        kind=ReviewKind.TAKEOVER,
        title="Take over",
        summary=summary,
        evidence={
            "summary": summary,
            "target": target,
            "agent_id": agent.id,
            "thread_id": thread.id,
        },
    )
    review_store.create_review(review)
    view = read_models.review_view(review)
    _publish(ev.REVIEW_CREATED, view)
    _publish(
        ev.APPROVAL_REQUESTED,
        {
            "review_id": review.id,
            "run_id": run.id,
            "thread_id": thread.id,
            "agent_id": agent.id,
            "action_class": "desktop_control",
            "resource": target,
            "summary": summary,
            "scope": "once",
        },
    )
    return review


async def wait_for_decision(
    review_id: str,
    control: Any,
    *,
    timeout: float | None = None,
) -> Review:
    """Wait until the review is resolved, the run is stopped, or it times out."""
    review = review_store.require_review(review_id)
    if review.status != ReviewStatus.PENDING:
        return review
    loop = asyncio.get_running_loop()
    event = asyncio.Event()
    _waiters[review_id] = (event, loop)
    timeout = timeout if timeout is not None else float(
        os.environ.get("PALIMIND_REVIEW_TIMEOUT", "600") or 600
    )
    cancel_task = asyncio.create_task(control.cancel_event.wait())
    event_task = asyncio.create_task(event.wait())
    try:
        done, _pending = await asyncio.wait(
            {event_task, cancel_task},
            timeout=max(0.01, timeout),
            return_when=asyncio.FIRST_COMPLETED,
        )
    finally:
        for task in (event_task, cancel_task):
            if not task.done():
                task.cancel()
    if control.cancelled:
        raise RunCancelled("Run cancelled while waiting for a decision")
    updated = review_store.get_review(review_id)
    if updated is None:
        raise ValidationError(f"Review disappeared: {review_id}")
    if updated.status == ReviewStatus.PENDING:
        updated = review_store.resolve_review(
            review_id,
            status=ReviewStatus.BLOCKED,
            decision="No decision before the timeout.",
            decided_by="system",
        )
        _publish(ev.REVIEW_RESOLVED, read_models.review_view(updated))
        _notify(review_id)
    return updated


def _record_rule(agent: Agent, action_class: str, decision: str, scope: str) -> None:
    rules = [dict(item) for item in agent.policy.rules]
    rules = [
        item
        for item in rules
        if not (
            str(item.get("action_class") or "") == action_class
            and str(item.get("scope") or "agent") == scope
        )
    ]
    rules.append(
        {
            "action_class": action_class,
            "decision": decision,
            "scope": scope,
            "resource_pattern": "",
        }
    )
    agent.policy.rules = rules
    agent_store.update_agent(agent)


def _task_id_from_review(review: Review) -> str:
    return str(review.evidence.get("task_id") or "")


def _after_outcome_approve(review: Review, preference: str) -> None:
    run = run_store.get_run(review.run_id)
    agent = agent_store.get_agent(run.agent_id) if run is not None else None
    if preference.strip() and agent is not None:
        memory_store.create_memory(
            agent.id,
            preference.strip(),
            type=MemoryType.PREFERENCE,
            source=review.id,
            confidence=0.9,
            status="pending",
        )
    task_id = _task_id_from_review(review)
    if task_id:
        from palimind.agent_os.services import work as work_service

        work_service.complete_task_from_review(task_id)


def approve(
    review_id: str,
    *,
    scope: str = "once",
    decision: str = "",
    preference: str = "",
    edited_args: dict[str, Any] | None = None,
) -> Review:
    review = review_store.require_review(review_id)
    if review.status != ReviewStatus.PENDING:
        return review
    scope = str(scope or "once").lower()
    if scope not in ("once", "task", "agent", "always"):
        raise ValidationError("scope must be once, task, agent or always")
    if edited_args is not None and review.kind == ReviewKind.APPROVAL:
        review = review_store.update_evidence(
            review_id, {**review.evidence, "edited_args": dict(edited_args)}
        )
    if review.kind == ReviewKind.APPROVAL and scope in ("agent", "always"):
        run = run_store.get_run(review.run_id)
        agent = agent_store.get_agent(run.agent_id) if run is not None else None
        action_class = str(review.evidence.get("action_class") or "")
        if agent is not None and action_class:
            _record_rule(agent, action_class, "allow", scope)
    if review.kind == ReviewKind.APPROVAL:
        allow_decision = "allow" if scope == "once" else f"allow:{scope}"
    else:
        allow_decision = decision or "approved"
    resolved = review_store.resolve_review(
        review_id,
        status=ReviewStatus.APPROVED,
        decision=allow_decision,
        decided_by="user",
    )
    if resolved.kind == ReviewKind.OUTCOME:
        _after_outcome_approve(resolved, preference)
    view = read_models.review_view(resolved)
    _publish(ev.REVIEW_RESOLVED, view)
    _publish(
        ev.APPROVAL_RESOLVED,
        {
            "review_id": resolved.id,
            "decision": "allow",
            "scope": scope,
            "kind": resolved.kind.value,
            "run_id": resolved.run_id,
        },
    )
    _notify(review_id)
    return resolved


def block(review_id: str, *, reason: str = "") -> Review:
    resolved = review_store.resolve_review(
        review_id,
        status=ReviewStatus.BLOCKED,
        decision=reason or "blocked",
        decided_by="user",
    )
    if resolved.kind == ReviewKind.OUTCOME:
        task_id = _task_id_from_review(resolved)
        if task_id:
            from palimind.agent_os.services import work as work_service

            work_service.fail_task_from_review(task_id, error=reason or "Outcome blocked")
    view = read_models.review_view(resolved)
    _publish(ev.REVIEW_RESOLVED, view)
    _publish(
        ev.APPROVAL_RESOLVED,
        {
            "review_id": resolved.id,
            "decision": "block",
            "scope": "once",
            "kind": resolved.kind.value,
            "run_id": resolved.run_id,
        },
    )
    _notify(review_id)
    return resolved


def answer(review_id: str, answer_text: str) -> Review:
    text = str(answer_text or "").strip()
    if not text:
        raise ValidationError("An answer is required")
    review = review_store.require_review(review_id)
    if review.kind != ReviewKind.QUESTION:
        raise ValidationError("This review is not a question")
    resolved = review_store.resolve_review(
        review_id,
        status=ReviewStatus.APPROVED,
        decision=text,
        decided_by="user",
    )
    view = read_models.review_view(resolved)
    _publish(ev.REVIEW_RESOLVED, view)
    _publish(
        ev.QUESTION_ANSWERED,
        {
            "review_id": resolved.id,
            "run_id": resolved.run_id,
            "answer": text,
            "thread_id": view.get("thread_id"),
        },
    )
    _notify(review_id)
    return resolved


def changes(review_id: str, *, decision: str = "") -> Review:
    resolved = review_store.resolve_review(
        review_id,
        status=ReviewStatus.CHANGES,
        decision=decision or "changes requested",
        decided_by="user",
    )
    if resolved.kind == ReviewKind.OUTCOME:
        task_id = _task_id_from_review(resolved)
        if task_id:
            from palimind.agent_os.services import work as work_service

            original = work_service.get_task(task_id)
            work_service.create_task(
                original["agent_id"],
                {
                    "title": f"Revise: {original['title'][:60]}",
                    "brief": decision or "Revise the outcome.",
                    "goal_id": original.get("goal_id") or "",
                    "origin": "user",
                    "priority": original.get("priority") or 0,
                    "metadata": {"redo_of": task_id, "review_id": resolved.id},
                },
            )
            work_service.complete_task_from_review(task_id)
    view = read_models.review_view(resolved)
    _publish(ev.REVIEW_RESOLVED, view)
    _publish(ev.WORK_CHANGED, {"scope": "review", "id": resolved.id})
    _notify(review_id)
    return resolved


def list_reviews(
    *,
    status: str = "",
    kind: str = "",
    agent_id: str = "",
    limit: int = 100,
) -> list[dict[str, Any]]:
    return [
        read_models.review_view(review)
        for review in review_store.list_reviews(
            status=status, kind=kind, agent_id=agent_id, limit=limit
        )
    ]


def pending(*, agent_id: str = "", limit: int = 100) -> list[dict[str, Any]]:
    return list_reviews(status="pending", agent_id=agent_id, limit=limit)


def reset_for_tests() -> None:
    for event, loop in list(_waiters.values()):
        try:
            if loop.is_running():
                loop.call_soon_threadsafe(event.set)
            else:
                event.set()
        except Exception:  # noqa: BLE001
            pass
    _waiters.clear()


__all__ = [
    "answer",
    "approve",
    "block",
    "changes",
    "create_approval",
    "create_outcome",
    "create_question",
    "create_takeover",
    "list_reviews",
    "pending",
    "reset_for_tests",
    "summarize_action",
    "wait_for_decision",
]
