"""Background trigger loop.

Started by the API server; tests call :func:`tick` directly so no wall clock is
involved.  One bounded tick scans due schedules and watchers, then pumps queued
tasks when their agent has capacity.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from palimind.agent_os.services import triggers as trigger_service

logger = logging.getLogger(__name__)


class TriggerEngine:
    def __init__(self, *, interval: float = 15.0) -> None:
        self.interval = max(1.0, float(interval))
        self._task: asyncio.Task | None = None
        self.running = False
        self.last_tick_at: float | None = None
        self.last_error = ""

    def start(self) -> bool:
        if os.environ.get("PALIMIND_TRIGGERS", "1").strip().lower() in ("0", "false", "off"):
            return False
        if self._task is not None and not self._task.done():
            return True
        self._task = asyncio.create_task(self._run())
        self.running = True
        return True

    async def _run(self) -> None:
        while True:
            try:
                import time

                self.last_tick_at = time.time()
                await asyncio.sleep(self.interval)
            except asyncio.CancelledError:
                raise
            try:
                trigger_service.tick()
                self.last_error = ""
            except Exception as exc:  # noqa: BLE001 - the loop must survive
                self.last_error = str(exc)
                logger.warning("Trigger tick failed: %s", exc)

    async def stop(self) -> None:
        self.running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "interval_seconds": self.interval,
            "last_tick_at": self.last_tick_at,
            "last_error": self.last_error,
        }


engine = TriggerEngine()


def start_engine() -> bool:
    return engine.start()


async def stop_engine() -> None:
    await engine.stop()


def status() -> dict[str, Any]:
    return engine.status()


__all__ = ["TriggerEngine", "engine", "start_engine", "status", "stop_engine"]
