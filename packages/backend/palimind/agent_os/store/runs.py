"""Durable agent runs."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import NotFoundError
from palimind.agent_os.domain.models import Run, RunStatus, utc_now
from palimind.agent_os.store import schema

_MAX_TRACE = 800


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _loads(value: str, fallback: object) -> object:
    try:
        parsed = json.loads(value or "null")
    except (TypeError, json.JSONDecodeError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def _row(row: sqlite3.Row) -> Run:
    return Run(
        id=row["id"],
        agent_id=row["agent_id"],
        task_id=row["task_id"] or "",
        thread_id=row["thread_id"] or "",
        provider=row["provider"] or "",
        model=row["model"] or "",
        status=RunStatus(row["status"]),
        input=row["input"] or "",
        output=row["output"] or "",
        trace=_loads(row["trace"], []),  # type: ignore[arg-type]
        usage=_loads(row["usage"], {}),  # type: ignore[arg-type]
        artifacts=_loads(row["artifacts"], []),  # type: ignore[arg-type]
        error=row["error"] or "",
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        review_id=row["review_id"] or "",
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def create_run(
    agent_id: str,
    *,
    thread_id: str = "",
    task_id: str = "",
    input: str = "",
    provider: str = "",
    model: str = "",
) -> Run:
    now = utc_now()
    run = Run(
        id=ids.run_id(),
        agent_id=agent_id,
        task_id=task_id,
        thread_id=thread_id,
        provider=provider,
        model=model,
        status=RunStatus.QUEUED,
        input=input,
        created_at=now,
        updated_at=now,
    )
    conn = schema.ensure_schema()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO agent_os_runs
                    (id, agent_id, task_id, thread_id, provider, model, status,
                     input, output, trace, usage, artifacts, error, started_at,
                     finished_at, review_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run.id,
                    run.agent_id,
                    run.task_id or None,
                    run.thread_id or None,
                    run.provider,
                    run.model,
                    run.status.value,
                    run.input,
                    run.output,
                    _json(run.trace),
                    _json(run.usage),
                    _json(run.artifacts),
                    run.error,
                    run.started_at,
                    run.finished_at,
                    run.review_id or None,
                    run.created_at,
                    run.updated_at,
                ),
            )
    finally:
        conn.close()
    return run


def get_run(run_id: str) -> Run | None:
    conn = schema.ensure_schema()
    try:
        row = conn.execute("SELECT * FROM agent_os_runs WHERE id = ?", (str(run_id),)).fetchone()
    finally:
        conn.close()
    return _row(row) if row is not None else None


def require_run(run_id: str) -> Run:
    run = get_run(run_id)
    if run is None:
        raise NotFoundError(f"Run not found: {run_id}")
    return run


def update_run(run: Run) -> Run:
    run.updated_at = utc_now()
    conn = schema.ensure_schema()
    try:
        with conn:
            cursor = conn.execute(
                """
                UPDATE agent_os_runs
                   SET task_id = ?, thread_id = ?, provider = ?, model = ?,
                       status = ?, output = ?, trace = ?, usage = ?, artifacts = ?,
                       error = ?, started_at = ?, finished_at = ?, review_id = ?,
                       updated_at = ?
                 WHERE id = ?
                """,
                (
                    run.task_id or None,
                    run.thread_id or None,
                    run.provider,
                    run.model,
                    run.status.value,
                    run.output,
                    _json(run.trace[-_MAX_TRACE:]),
                    _json(run.usage),
                    _json(run.artifacts),
                    run.error,
                    run.started_at,
                    run.finished_at,
                    run.review_id or None,
                    run.updated_at,
                    run.id,
                ),
            )
            if cursor.rowcount == 0:
                raise NotFoundError(f"Run not found: {run.id}")
    finally:
        conn.close()
    return run


def append_trace(run_id: str, item: dict[str, Any]) -> None:
    conn = schema.ensure_schema()
    try:
        with conn:
            row = conn.execute(
                "SELECT trace FROM agent_os_runs WHERE id = ?", (str(run_id),)
            ).fetchone()
            if row is None:
                raise NotFoundError(f"Run not found: {run_id}")
            trace = _loads(row["trace"], [])
            assert isinstance(trace, list)
            trace.append(dict(item))
            conn.execute(
                "UPDATE agent_os_runs SET trace = ?, updated_at = ? WHERE id = ?",
                (_json(trace[-_MAX_TRACE:]), utc_now(), str(run_id)),
            )
    finally:
        conn.close()


def start_run(run_id: str) -> Run:
    run = require_run(run_id)
    run.status = RunStatus.RUNNING
    run.started_at = utc_now()
    run.updated_at = run.started_at
    return update_run(run)


def finish_run(
    run_id: str,
    *,
    status: RunStatus | str,
    output: str = "",
    error: str = "",
) -> Run:
    run = require_run(run_id)
    run.status = status if isinstance(status, RunStatus) else RunStatus(str(status))
    if output:
        run.output = output
    if error:
        run.error = error
    run.finished_at = utc_now()
    run.updated_at = run.finished_at
    return update_run(run)


def list_runs(
    agent_id: str = "",
    *,
    thread_id: str = "",
    task_id: str = "",
    status: str = "",
    limit: int = 50,
) -> list[Run]:
    conn = schema.ensure_schema()
    try:
        clauses: list[str] = []
        params: list[object] = []
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(str(agent_id))
        if thread_id:
            clauses.append("thread_id = ?")
            params.append(str(thread_id))
        if task_id:
            clauses.append("task_id = ?")
            params.append(str(task_id))
        if status:
            statuses = [item.strip() for item in str(status).split(",") if item.strip()]
            clauses.append("status IN (" + ",".join("?" for _ in statuses) + ")")
            params.extend(statuses)
        sql = "SELECT * FROM agent_os_runs"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 500)))
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [_row(row) for row in rows]


def running_run(thread_id: str) -> Run | None:
    runs = list_runs(thread_id=thread_id, status="running", limit=1)
    return runs[0] if runs else None


def latest_run(agent_id: str) -> Run | None:
    runs = list_runs(agent_id, limit=1)
    return runs[0] if runs else None
