"""Agent daemon interface.

The tray app and login-start integration land in v2.1.  This module defines the
lifecycle contract now so the API/Tauri layer can be wired to one abstraction
without changing the engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass
class DaemonState:
    running: bool = False
    started_at: str | None = None
    last_tick_at: str | None = None
    mode: str = "foreground"
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "started_at": self.started_at,
            "last_tick_at": self.last_tick_at,
            "mode": self.mode,
            "metadata": dict(self.metadata),
        }


@runtime_checkable
class AgentDaemon(Protocol):
    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    def status(self) -> DaemonState: ...
    async def on_boot(self) -> None: ...
    async def on_shutdown(self) -> None: ...
    async def on_resume(self) -> None: ...
    async def on_suspend(self) -> None: ...


class LocalDaemon:
    """No-op daemon used by the foreground server.

    It owns the same lifecycle hooks the tray/service daemon will call later.
    Background execution is deliberately not implemented in the 8-week window.
    """

    def __init__(self) -> None:
        self.state = DaemonState(mode="foreground")

    async def start(self) -> None:
        from palimind.agent_os.triggers import engine as trigger_engine

        trigger_engine.start_engine()
        self.state.running = True

    async def stop(self) -> None:
        from palimind.agent_os.triggers import engine as trigger_engine

        await trigger_engine.stop_engine()
        self.state.running = False

    def status(self) -> DaemonState:
        from palimind.agent_os.triggers import engine as trigger_engine

        self.state.running = bool(trigger_engine.status().get("running"))
        return self.state

    async def on_boot(self) -> None:
        await self.start()

    async def on_shutdown(self) -> None:
        await self.stop()

    async def on_resume(self) -> None:
        await self.start()

    async def on_suspend(self) -> None:
        await self.stop()


daemon = LocalDaemon()

__all__ = ["AgentDaemon", "DaemonState", "LocalDaemon", "daemon"]
