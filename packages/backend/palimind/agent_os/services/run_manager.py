"""Process-local handles for in-flight runs.

Chat and task runs share one registry so Stop works from the Control Room, the
chat surface or a task panel.  Durable run state stays in SQLite; this module
only owns the asyncio task and cancellation event for the lifetime of a run.
"""

from __future__ import annotations

import asyncio

from palimind.agent_os.domain.errors import NotFoundError
from palimind.agent_os.domain.models import Run, RunStatus
from palimind.agent_os.engine.loop import RunControl
from palimind.agent_os.store import runs as run_store

_controls: dict[str, RunControl] = {}
_tasks: set[asyncio.Task] = set()


def register(control: RunControl, task: asyncio.Task) -> None:
    control.task = task
    _controls[control.run_id] = control
    _tasks.add(task)

    def _cleanup(done: asyncio.Task) -> None:
        _tasks.discard(done)
        current = _controls.get(control.run_id)
        if current is not None and current.task is done:
            _controls.pop(control.run_id, None)

    task.add_done_callback(_cleanup)


def control_for(run_id: str) -> RunControl | None:
    return _controls.get(run_id)


def stop(run_id: str) -> Run:
    run = run_store.get_run(run_id)
    if run is None:
        raise NotFoundError(f"Run not found: {run_id}")
    control = _controls.get(run_id)
    if control is not None:
        control.cancel()
    elif run.status in (RunStatus.RUNNING, RunStatus.QUEUED, RunStatus.WAITING):
        run.status = RunStatus.CANCELLED
        run_store.update_run(run)
    return run_store.get_run(run_id) or run


async def wait(run_id: str, timeout: float = 120.0) -> Run:
    control = _controls.get(run_id)
    if control is not None and control.task is not None:
        try:
            await asyncio.wait_for(asyncio.shield(control.task), timeout=timeout)
        except (asyncio.CancelledError, TimeoutError):
            pass
    run = run_store.get_run(run_id)
    if run is None:
        raise NotFoundError(f"Run not found: {run_id}")
    return run


def active_runs() -> int:
    return sum(1 for control in _controls.values() if not control.task or not control.task.done())


def reset_for_tests() -> None:
    for task in list(_tasks):
        task.cancel()
    _tasks.clear()
    _controls.clear()


__all__ = ["active_runs", "control_for", "register", "reset_for_tests", "stop", "wait"]
