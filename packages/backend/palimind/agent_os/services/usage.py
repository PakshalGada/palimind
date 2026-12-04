"""Budget checks and usage meters.

Budgets live on the agent policy as ``tokens``, ``cost``, ``minutes`` and
``runs_per_day``.  The engine asks this service before a run and after every
turn so a runaway loop stops at the limit instead of overspending.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from palimind.agent_os.domain.models import Agent, Run, RunStatus
from palimind.agent_os.store import runs as run_store

DEFAULT_ASK_AT = 0.8


def _epoch(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _budgets(agent: Agent) -> dict[str, float]:
    raw = dict(agent.policy.budgets or {})
    aliases = {
        "tokens": ("tokens", "max_tokens", "token_budget"),
        "cost": ("cost", "max_cost", "cost_budget"),
        "minutes": ("minutes", "max_minutes", "minute_budget"),
        "runs_per_day": ("runs_per_day", "max_runs_per_day", "runs"),
    }
    out: dict[str, float] = {}
    for key, names in aliases.items():
        for name in names:
            if raw.get(name) not in (None, ""):
                out[key] = _number(raw.get(name))
                break
    if "ask_at" in raw:
        out["ask_at"] = max(0.1, min(_number(raw.get("ask_at")), 1.0))
    else:
        out["ask_at"] = DEFAULT_ASK_AT
    return {key: value for key, value in out.items() if value > 0 or key == "ask_at"}


def _today_prefix() -> str:
    return datetime.now(UTC).date().isoformat()


def today_runs(agent_id: str) -> list[Run]:
    prefix = _today_prefix()
    return [
        run
        for run in run_store.list_runs(agent_id, limit=500)
        if str(run.created_at or "").startswith(prefix)
    ]


def totals(runs: list[Run]) -> dict[str, Any]:
    tokens = 0
    cost = 0.0
    minutes = 0.0
    cpu_ms = 0
    peak_memory_kb = 0
    completed = 0
    for run in runs:
        usage = run.usage or {}
        tokens += int(_number(usage.get("prompt_tokens")) + _number(usage.get("completion_tokens")))
        cost += _number(usage.get("cost"))
        cpu_ms += int(_number(usage.get("cpu_ms")))
        peak_memory_kb = max(peak_memory_kb, int(_number(usage.get("peak_memory_kb"))))
        started = _epoch(run.started_at)
        finished = _epoch(run.finished_at)
        if started and finished and finished >= started:
            minutes += (finished - started) / 60.0
        if run.status is RunStatus.COMPLETED:
            completed += 1
    return {
        "runs": len(runs),
        "completed": completed,
        "tokens": tokens,
        "cost": round(cost, 6),
        "minutes": round(minutes, 2),
        "cpu_ms": cpu_ms,
        "peak_memory_kb": peak_memory_kb,
    }


def _check(usage: dict[str, Any], budgets: dict[str, float]) -> dict[str, Any]:
    ask_at = float(budgets.get("ask_at") or DEFAULT_ASK_AT)
    checks: list[tuple[str, float, float, str]] = []
    if budgets.get("tokens"):
        checks.append(("tokens", float(usage["tokens"]), budgets["tokens"], "tokens"))
    if budgets.get("cost"):
        checks.append(("cost", float(usage["cost"]), budgets["cost"], "dollars"))
    if budgets.get("minutes"):
        checks.append(("minutes", float(usage["minutes"]), budgets["minutes"], "minutes"))
    if budgets.get("runs_per_day"):
        checks.append(
            ("runs_per_day", float(usage["runs"]), budgets["runs_per_day"], "runs today")
        )
    ratio = 0.0
    reason = ""
    decision = "allow"
    for name, used, limit, unit in checks:
        if limit <= 0:
            continue
        current = used / limit
        if current > ratio:
            ratio = current
            reason = f"{used:g} of {limit:g} {unit} used"
        if current >= 1.0:
            decision = "block"
        elif current >= ask_at and decision == "allow":
            decision = "ask"
    return {
        "decision": decision,
        "reason": reason,
        "ratio": round(min(ratio, 1.0), 4),
        "ask_at": ask_at,
    }


def summary(agent: Agent) -> dict[str, Any]:
    runs = today_runs(agent.id)
    usage = totals(runs)
    budgets = _budgets(agent)
    return {
        "agent_id": agent.id,
        "period": "today",
        "usage": usage,
        "budgets": budgets,
        "state": _check(usage, budgets),
    }


def run_start_check(agent: Agent) -> dict[str, Any]:
    runs = today_runs(agent.id)
    usage = totals(runs)
    budgets = _budgets(agent)
    check = _check(usage, budgets)
    if budgets.get("runs_per_day") and usage["runs"] >= budgets["runs_per_day"]:
        check = {
            **check,
            "decision": "block",
            "reason": f"{usage['runs']:g} of {budgets['runs_per_day']:g} runs today",
        }
    return check


def run_progress_check(agent: Agent, run: Run, elapsed_seconds: float) -> dict[str, Any]:
    runs = today_runs(agent.id)
    usage = totals([item for item in runs if item.id != run.id])
    current = run.usage or {}
    usage["tokens"] += int(
        _number(current.get("prompt_tokens")) + _number(current.get("completion_tokens"))
    )
    usage["cost"] += _number(current.get("cost"))
    usage["cpu_ms"] += int(_number(current.get("cpu_ms")))
    usage["peak_memory_kb"] = max(
        int(usage.get("peak_memory_kb") or 0),
        int(_number(current.get("peak_memory_kb"))),
    )
    usage["minutes"] += max(0.0, float(elapsed_seconds)) / 60.0
    usage["runs"] += 1
    budgets = _budgets(agent)
    return _check(usage, budgets)


__all__ = [
    "run_progress_check",
    "run_start_check",
    "summary",
    "today_runs",
    "totals",
]
