"""Remote desktop streaming behind a transport boundary.

A session is ephemeral: it belongs to one agent, has one viewer role, and
captures frames on demand instead of holding a long-lived screen stream.  The
transport is pluggable so the host can use the local screenshot driver while
tests use deterministic frames.
"""

from __future__ import annotations

import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


class RemoteDesktopError(RuntimeError):
    pass


@runtime_checkable
class StreamTransport(Protocol):
    name: str

    def capture(self) -> bytes | None: ...

    def close(self) -> None: ...


class DriverFrameTransport:
    """Capture one frame at a time from the active Computer Use driver."""

    name = "driver"

    def __init__(self, driver: Any | None = None) -> None:
        if driver is None:
            from palimind.agents.tools.desktop.driver import get_driver

            driver = get_driver()
        self.driver = driver

    def capture(self) -> bytes | None:
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp.close()
        path = Path(tmp.name)
        try:
            result = self.driver.screenshot(str(path))
            if not result.get("ok"):
                return None
            actual = Path(str(result.get("path") or path))
            data = actual.read_bytes()
            return data[:8_000_000] if data else None
        except Exception:  # noqa: BLE001 - a frame failure is not a session failure
            return None
        finally:
            path.unlink(missing_ok=True)

    def close(self) -> None:
        return None


class FakeStreamTransport:
    """Deterministic transport for tests and local demos."""

    name = "fake"

    def __init__(self, frames: list[bytes] | None = None) -> None:
        self.frames = list(frames or [b"\x89PNG\r\n\x1a\nfake-frame"])
        self.index = 0
        self.closed = False

    def capture(self) -> bytes | None:
        if self.closed or not self.frames:
            return None
        frame = self.frames[self.index % len(self.frames)]
        self.index += 1
        return frame

    def close(self) -> None:
        self.closed = True


@dataclass
class StreamSession:
    id: str
    agent_id: str
    transport: StreamTransport
    actor: str = ""
    created_at: float = field(default_factory=time.time)
    last_frame_at: float = 0.0
    status: str = "active"
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "agent_id": self.agent_id,
            "transport": getattr(self.transport, "name", "unknown"),
            "actor": self.actor,
            "created_at": self.created_at,
            "last_frame_at": self.last_frame_at,
            "status": self.status,
            "error": self.error,
        }


class RemoteDesktopGateway:
    def __init__(self, *, max_sessions: int = 4) -> None:
        self.max_sessions = max(1, int(max_sessions or 4))
        self._sessions: dict[str, StreamSession] = {}
        self._lock = threading.RLock()

    def start(
        self,
        agent_id: str,
        *,
        transport: StreamTransport | None = None,
        actor: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            active = [item for item in self._sessions.values() if item.status == "active"]
            if len(active) >= self.max_sessions:
                raise RemoteDesktopError(
                    f"At most {self.max_sessions} remote desktop sessions can be active"
                )
            session = StreamSession(
                id=f"stream_{uuid.uuid4().hex[:16]}",
                agent_id=str(agent_id),
                transport=transport or DriverFrameTransport(),
                actor=str(actor),
            )
            self._sessions[session.id] = session
            return session.to_dict()

    def get(self, session_id: str) -> StreamSession:
        with self._lock:
            session = self._sessions.get(str(session_id))
        if session is None:
            raise RemoteDesktopError("Remote desktop session not found")
        return session

    def stop(self, session_id: str) -> dict[str, Any]:
        session = self.get(session_id)
        with self._lock:
            if session.status == "stopped":
                return session.to_dict()
            session.status = "stopped"
            try:
                session.transport.close()
            except Exception:  # noqa: BLE001
                pass
        return session.to_dict()

    def capture(self, session_id: str) -> bytes | None:
        session = self.get(session_id)
        if session.status != "active":
            return None
        frame = session.transport.capture()
        if frame:
            session.last_frame_at = time.time()
        return frame

    def list_sessions(self, agent_id: str = "") -> list[dict[str, Any]]:
        with self._lock:
            rows = list(self._sessions.values())
        return [
            item.to_dict()
            for item in rows
            if not agent_id or item.agent_id == str(agent_id)
        ]

    def stop_agent(self, agent_id: str) -> int:
        stopped = 0
        for session in list(self._sessions.values()):
            if session.agent_id == str(agent_id) and session.status == "active":
                self.stop(session.id)
                stopped += 1
        return stopped

    def reset_for_tests(self) -> None:
        with self._lock:
            for session in self._sessions.values():
                try:
                    session.transport.close()
                except Exception:  # noqa: BLE001
                    pass
            self._sessions.clear()


gateway = RemoteDesktopGateway()


__all__ = [
    "DriverFrameTransport",
    "FakeStreamTransport",
    "RemoteDesktopError",
    "RemoteDesktopGateway",
    "StreamSession",
    "StreamTransport",
    "gateway",
]
