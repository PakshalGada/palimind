"""Turn-trace timeline for Agent OS v2."""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain.models import Run


def _kind(item: dict[str, Any]) -> str:
    if item.get("type") == "run.tool":
        tool = str(item.get("tool") or "").lower()
        if "memory" in tool or tool in ("remember", "forget"):
            return "memory"
        if "skill" in tool:
            return "skill"
        return "tool"
    phase = str(item.get("phase") or "").lower()
    if phase == "thought":
        return "thought"
    if phase == "waiting":
        return "waiting"
    return "step"


def timeline(run: Run) -> dict[str, Any]:
    started = float(run.started_at and _epoch(run.started_at) or 0.0)
    items: list[dict[str, Any]] = []
    for index, raw in enumerate(run.trace):
        item = dict(raw)
        kind = _kind(item)
        at = float(item.get("ts") or 0.0)
        items.append(
            {
                "index": index,
                "kind": kind,
                "type": item.get("type"),
                "label": item.get("label") or item.get("tool") or kind,
                "phase": item.get("phase") or "",
                "tool": item.get("tool") or "",
                "status": item.get("status") or "",
                "duration_ms": int(item.get("duration_ms") or 0),
                "output": str(item.get("output") or "")[:2000],
                "error": str(item.get("error") or "")[:2000],
                "at": round(max(0.0, at - started), 3) if started and at else None,
            }
        )
    finished = float(_epoch(run.finished_at)) if run.finished_at else None
    duration_ms = int(max(0.0, finished - started) * 1000) if started and finished else 0
    usage = dict(run.usage or {})
    return {
        "run_id": run.id,
        "thread_id": run.thread_id,
        "agent_id": run.agent_id,
        "status": str(getattr(run.status, "value", run.status)),
        "output": run.output,
        "error": run.error,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "duration_ms": duration_ms,
        "usage": {
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "estimated_cost_usd": float(usage.get("estimated_cost_usd") or 0),
            "cpu_ms": int(usage.get("cpu_ms") or 0),
            "peak_memory_kb": int(usage.get("peak_memory_kb") or 0),
        },
        "items": items,
    }


def _epoch(value: str | None) -> float:
    if not value:
        return 0.0
    try:
        from datetime import datetime

        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


__all__ = ["timeline"]
