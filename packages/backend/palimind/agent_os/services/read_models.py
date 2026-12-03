"""Read-side helpers for the Control Room and Agent Home."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from palimind.agent_os.domain.models import Agent, Review, Run, RunStatus
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import reviews as review_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import threads as thread_store
from palimind.agent_os.store import work as work_store


def _epoch(value: str | None) -> float | None:
    if not value:
        return None
    from datetime import datetime

    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def agent_ref(agent: Agent | None) -> dict[str, Any]:
    if agent is None:
        return {"id": "", "name": "", "display_name": "", "status": "idle"}
    return {
        "id": agent.id,
        "name": agent.name,
        "display_name": agent.display_name or agent.name,
        "role": agent.role,
        "status": agent.status.value,
        "model": agent.model.to_dict(),
    }


def review_view(review: Review) -> dict[str, Any]:
    run = run_store.get_run(review.run_id)
    agent = agent_store.get_agent(run.agent_id) if run is not None else None
    thread = thread_store.get_thread(run.thread_id) if run is not None and run.thread_id else None
    return {
        **review.to_dict(),
        "agent_id": run.agent_id if run is not None else "",
        "agent_name": (agent.label if agent is not None else ""),
        "thread_id": run.thread_id if run is not None else "",
        "task_id": run.task_id if run is not None else "",
        "run_status": run.status.value if run is not None else "",
        "thread_title": thread.title if thread is not None else "",
        "age_seconds": max(
            0, int(utc_now_timestamp() - (_epoch(review.created_at) or utc_now_timestamp()))
        ),
    }


def utc_now_timestamp() -> float:
    from datetime import UTC, datetime

    return datetime.now(UTC).timestamp()


def run_step(run: Run) -> str:
    for item in reversed(run.trace):
        if item.get("type") == "run.tool":
            tool = str(item.get("tool") or "tool")
            status = str(item.get("status") or "")
            return f"{tool} · {status}" if status else tool
        label = item.get("label")
        if label:
            return str(label)[:120]
    if run.status is RunStatus.WAITING:
        return "Waiting for you"
    if run.status is RunStatus.QUEUED:
        return "Queued"
    return "Working"


def working_view(run: Run) -> dict[str, Any]:
    agent = agent_store.get_agent(run.agent_id)
    thread = thread_store.get_thread(run.thread_id) if run.thread_id else None
    task = work_store.get_task(run.task_id) if run.task_id else None
    title = (
        task.title
        if task is not None
        else (run.input or (thread.title if thread is not None else "")) or "Working"
    )
    return {
        "run_id": run.id,
        "agent": agent_ref(agent),
        "thread_id": run.thread_id,
        "task_id": run.task_id,
        "task": (
            {"id": task.id, "title": task.title, "status": task.status.value}
            if task is not None
            else None
        ),
        "title": title,
        "step": run_step(run),
        "started_at": run.started_at,
        "started_epoch": _epoch(run.started_at),
        "usage": run.usage,
        "controls": {
            "stop": run.status in (RunStatus.RUNNING, RunStatus.WAITING),
            "steer": False,
            "desk": bool(agent and agent.capabilities.desk_profile),
        },
    }


def outcome_view(run: Run) -> dict[str, Any]:
    agent = agent_store.get_agent(run.agent_id)
    thread = thread_store.get_thread(run.thread_id) if run.thread_id else None
    task = work_store.get_task(run.task_id) if run.task_id else None
    pending = review_store.pending_for_run(run.id)
    summary = (run.output or "").strip().splitlines()[0][:180] if run.output else "Completed"
    return {
        "run_id": run.id,
        "agent": agent_ref(agent),
        "thread_id": run.thread_id,
        "task_id": run.task_id,
        "task": (
            {"id": task.id, "title": task.title, "status": task.status.value}
            if task is not None
            else None
        ),
        "title": (task.title if task is not None else (thread.title if thread is not None else ""))
        or (run.input or "Completed")[:120],
        "summary": summary,
        "output": run.output,
        "finished_at": run.finished_at,
        "finished_epoch": _epoch(run.finished_at or run.created_at),
        "artifacts": run.artifacts,
        "review_id": pending.id if pending is not None else "",
        "needs_review": pending is not None,
    }


def activity_for_run(run: Run) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for entry in run.trace[-30:]:
        kind = str(entry.get("type") or "")
        if kind in ("run.tool", "run.step", "approval.requested", "approval.resolved"):
            items.append(
                {
                    "at": entry.get("ts") or run.finished_at or run.started_at or run.created_at,
                    "kind": kind,
                    "label": entry.get("label")
                    or entry.get("tool")
                    or entry.get("summary")
                    or kind,
                    "status": entry.get("status") or "",
                    "run_id": run.id,
                }
            )
    return items


def workspace_view(agent: Agent) -> dict[str, Any]:
    files: list[dict[str, Any]] = []
    raw = str(agent.workspace.dir or "").strip()
    root = Path(raw).expanduser() if raw else Path.home() / ".palimind" / "agent_workspaces" / agent.id
    if root.is_dir():
        try:
            for path in sorted(root.rglob("*")):
                if path.is_file() and not any(
                    part.startswith(".") for part in path.relative_to(root).parts
                ):
                    files.append(
                        {
                            "name": path.name,
                            "path": str(path),
                            "size": path.stat().st_size,
                        }
                    )
                if len(files) >= 50:
                    break
        except OSError:
            pass
    artifacts: list[dict[str, Any]] = []
    for run in run_store.list_runs(agent.id, limit=20):
        for artifact in run.artifacts:
            if isinstance(artifact, dict):
                artifacts.append({**artifact, "run_id": run.id})
        if len(artifacts) >= 30:
            break
    return {"files": files, "artifacts": artifacts[:30], "root": str(root)}


def json_preview(value: object, limit: int = 400) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        text = str(value)
    return text if len(text) <= limit else text[:limit] + "…"
