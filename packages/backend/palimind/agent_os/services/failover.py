"""Retry a failed turn on a configured backup model.

OpenBot only fails over when the turn did no work: a provider can die after
the model has already written text or called a tool, and replaying that would
duplicate side effects.  We apply the same rule here.

The primary provider is probed before the turn by the engine.  This module
handles the case where the provider is reachable at probe time but fails while
the turn runs.
"""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain.models import Run, RunStatus
from palimind.agent_os.engine.loop import AgentEngine, RunControl
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import threads as thread_store


def _did_work(run: Run) -> bool:
    """Whether the failed turn produced a tool call or any output."""
    if str(run.output or "").strip():
        return True
    for item in run.trace:
        if str(item.get("type") or "") == ev.RUN_TOOL:
            return True
    usage = run.usage or {}
    try:
        return int(usage.get("completion_tokens") or 0) > 0
    except (TypeError, ValueError):
        return False


def _fallbacks(agent: Any) -> list[dict[str, Any]]:
    return [item for item in (agent.model.fallback or []) if isinstance(item, dict)]


async def run_with_failover(
    engine: AgentEngine,
    agent: Any,
    thread: Any,
    run: Run,
    text: str,
    control: RunControl,
) -> Run:
    """Run one turn, retrying on a backup model when it did no work."""
    try:
        await engine.run(agent, thread, run, user_text=text, control=control)
    except Exception as exc:  # noqa: BLE001 - provider setup failures are retryable
        run.status = RunStatus.FAILED
        run.error = str(exc)
        run_store.update_run(run)
    current = run_store.get_run(run.id) or run
    if current.status is not RunStatus.FAILED or _did_work(current):
        return current
    original_provider = agent.model.provider
    original_model = agent.model.model
    for fallback in _fallbacks(agent):
        provider = str(fallback.get("provider") or "").strip()
        model = str(fallback.get("model") or "").strip()
        if not provider:
            continue
        if provider == original_provider and model == original_model:
            continue
        agent.model.provider = provider
        agent.model.model = model or original_model
        # A failed session may be unusable; start a fresh one on the backup.
        thread.provider_session_id = ""
        try:
            thread_store.set_provider_session(thread.id, "")
        except Exception:  # noqa: BLE001 - best effort
            pass
        current.error = ""
        current.status = RunStatus.RUNNING
        run_store.update_run(current)
        try:
            ev.publish_sync(
                ev.SYSTEM_WARNING,
                {
                    "agent_id": agent.id,
                    "code": "model_fallback",
                    "message": f"Retrying on backup model {provider}/{agent.model.model}.",
                },
            )
        except Exception:  # noqa: BLE001
            pass
        try:
            await engine.run(
                agent,
                thread,
                current,
                user_text=text,
                control=RunControl(
                    run_id=current.id, thread_id=thread.id, agent_id=agent.id
                ),
            )
        except Exception as exc:  # noqa: BLE001 - try the next backup
            current.status = RunStatus.FAILED
            current.error = str(exc)
            run_store.update_run(current)
        current = run_store.get_run(run.id) or current
        if current.status is not RunStatus.FAILED:
            return current
        if _did_work(current):
            return current
    # No backup recovered: keep the original selection so the UI is honest.
    agent.model.provider = original_provider
    agent.model.model = original_model
    return current


__all__ = ["run_with_failover"]
