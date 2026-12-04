"""In-turn subagents for Agent OS v2.

A parent turn can start a child agent, wait for its answer, and receive it as a
tool result.  Depth and per-turn fan-out are bounded; a child cannot receive
tool packs or autonomy broader than the parent.
"""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.models import Message, ThreadKind
from palimind.agent_os.engine.loop import AgentEngine, RunControl
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import subagents as subagent_store
from palimind.agent_os.store import threads as thread_store

MAX_DEPTH = 2
MAX_CHILDREN = 8


class SubagentError(RuntimeError):
    pass


def _resolve(child_ref: str) -> Any:
    agent = agent_store.get_agent(str(child_ref)) or agent_store.get_agent_by_name(str(child_ref))
    if agent is None:
        raise SubagentError(f"subagent not found: {child_ref}")
    return agent


def check_policy(parent: Any, child: Any, *, depth: int, parent_run_id: str) -> None:
    if depth >= MAX_DEPTH:
        raise SubagentError(f"subagent depth limit is {MAX_DEPTH}")
    if str(child.id) == str(parent.id):
        raise SubagentError("an agent cannot start itself as a subagent")
    if child.archived_at:
        raise SubagentError("this subagent is archived")
    if child.hidden_at:
        raise SubagentError("this subagent is hidden")
    if subagent_store.count_for_run(parent_run_id) >= MAX_CHILDREN:
        raise SubagentError(f"at most {MAX_CHILDREN} subagents per turn")
    parent_packs = {str(item) for item in parent.capabilities.tool_packs}
    child_packs = {str(item) for item in child.capabilities.tool_packs}
    if "auto" not in parent_packs and not child_packs <= parent_packs:
        raise SubagentError("the subagent has tool packs the parent does not have")
    parent_autonomy = str(parent.policy.autonomy or "ask").lower()
    child_autonomy = str(child.policy.autonomy or "ask").lower()
    if child_autonomy in ("act", "high") and parent_autonomy not in ("act", "high"):
        raise SubagentError("the subagent has broader autonomy than the parent")


async def run_subagent(
    engine: AgentEngine,
    parent: Any,
    parent_run_id: str,
    child_ref: str,
    brief: str,
    *,
    depth: int = 0,
) -> dict[str, Any]:
    child = _resolve(child_ref)
    text = str(brief or "").strip()
    if not text:
        raise SubagentError("a subagent brief is required")
    check_policy(parent, child, depth=depth + 1, parent_run_id=parent_run_id)
    link = subagent_store.create(
        parent_run_id,
        parent.id,
        child.id,
        depth=depth + 1,
        brief=text,
    )
    thread = thread_store.create_thread(
        child.id, title=text[:70], kind=ThreadKind.CHAT
    )
    message = Message(
        id=ids.message_id(),
        thread_id=thread.id,
        author_kind="agent",
        author_id=parent.id,
        role="user",
        content=text,
    )
    thread_store.append_message(message)
    run = run_store.create_run(
        child.id,
        thread_id=thread.id,
        input=text,
        provider=child.model.provider,
        model=child.model.model,
    )
    subagent_store.update(
        link["id"],
        status="running",
        child_run_id=run.id,
        child_thread_id=thread.id,
    )
    control = RunControl(run_id=run.id, thread_id=thread.id, agent_id=child.id)
    try:
        await engine.run(
            child,
            thread,
            run,
            user_text=text,
            control=control,
            subagent_depth=depth + 1,
        )
    except Exception as exc:  # noqa: BLE001 - the child failure is the tool result
        subagent_store.mark_terminal(link["id"], "failed", error=str(exc), run_id=run.id)
        return {
            "id": link["id"],
            "agent_id": child.id,
            "agent_name": child.label,
            "run_id": run.id,
            "status": "failed",
            "error": str(exc),
            "result": "",
        }
    final = run_store.get_run(run.id) or run
    status = str(getattr(final.status, "value", final.status))
    result = str(final.output or "")
    subagent_store.mark_terminal(
        link["id"],
        "completed" if status == "completed" else status,
        result=result,
        error=final.error or "",
        run_id=final.id,
    )
    return {
        "id": link["id"],
        "agent_id": child.id,
        "agent_name": child.label,
        "run_id": run.id,
        "status": "completed" if status == "completed" else status,
        "result": result,
        "error": final.error or "",
    }


def list_for_run(parent_run_id: str) -> list[dict[str, Any]]:
    return subagent_store.list_for_run(parent_run_id)


__all__ = [
    "MAX_CHILDREN",
    "MAX_DEPTH",
    "SubagentError",
    "check_policy",
    "list_for_run",
    "run_subagent",
]
