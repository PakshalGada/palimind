"""Remote desktop streaming behind a transport boundary.

A session is ephemeral: it belongs to one agent, has one viewer role, and
captures frames on demand instead of holding a long-lived screen stream.  The
transport is pluggable so the host can use the local screenshot driver while
tests use deterministic frames.
"""

from __future__ import annotations

import io
import os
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


def compress_frame(data: bytes, *, format: str = "jpeg", quality: int = 75) -> bytes:
    """Compress a screenshot for the media channel.

    JPEG is the default because it is available everywhere and small enough for
    a low-latency viewer. WebP is used when explicitly selected. Invalid input
    is returned unchanged so a test/demo frame cannot crash a session.
    """
    fmt = str(format or "jpeg").lower()
    if fmt not in ("jpeg", "jpg", "webp", "png"):
        fmt = "jpeg"
    if fmt == "png":
        return data
    try:
        from PIL import Image

        image = Image.open(io.BytesIO(data)).convert("RGB")
        out = io.BytesIO()
        if fmt == "webp":
            image.save(out, format="WEBP", quality=max(20, min(int(quality), 95)), method=4)
        else:
            image.save(
                out,
                format="JPEG",
                quality=max(20, min(int(quality), 95)),
                optimize=True,
                progressive=True,
            )
        return out.getvalue()
    except Exception:  # noqa: BLE001 - keep the frame usable
        return data


class FramePacer:
    """Allow at most one capture per interval; injected clock for tests."""

    def __init__(self, fps: float = 10.0, *, clock: Any | None = None) -> None:
        fps = max(0.1, float(fps or 10.0))
        self.interval = 1.0 / fps
        self.clock = clock or time.monotonic
        self.last = -self.interval

    def allow(self) -> bool:
        now = float(self.clock())
        if now - self.last < self.interval:
            return False
        self.last = now
        return True


class DriverFrameTransport:
    """Capture one frame at a time from the active Computer Use driver."""

    name = "driver"

    def __init__(
        self,
        driver: Any | None = None,
        *,
        format: str | None = None,
        quality: int | None = None,
        fps: float | None = None,
        clock: Any | None = None,
    ) -> None:
        if driver is None:
            from palimind.agents.tools.desktop.driver import get_driver

            driver = get_driver()
        self.driver = driver
        self.format = str(
            format or os.environ.get("PALIMIND_DESKTOP_FRAME_FORMAT", "jpeg")
        ).lower()
        if self.format not in ("jpeg", "jpg", "webp", "png"):
            self.format = "jpeg"
        self.quality = int(
            quality
            if quality is not None
            else os.environ.get("PALIMIND_DESKTOP_FRAME_QUALITY", "75")
        )
        self.pacer = FramePacer(
            float(fps if fps is not None else os.environ.get("PALIMIND_DESKTOP_FRAME_FPS", "10")),
            clock=clock,
        )
        self.last_frame: bytes | None = None

    def capture(self) -> bytes | None:
        if not self.pacer.allow() and self.last_frame is not None:
            return self.last_frame
        tmp = tempfile.NamedTemporaryFile(suffix=".png", delete=False)
        tmp.close()
        path = Path(tmp.name)
        try:
            result = self.driver.screenshot(str(path))
            if not result.get("ok"):
                return None
            actual = Path(str(result.get("path") or path))
            data = actual.read_bytes()
            if not data:
                return None
            frame = compress_frame(
                data[:8_000_000], format=self.format, quality=self.quality
            )
            self.last_frame = frame
            return frame
        except Exception:  # noqa: BLE001 - a frame failure is not a session failure
            return None
        finally:
            path.unlink(missing_ok=True)

    def close(self) -> None:
        return None


class CompressedFrameTransport(DriverFrameTransport):
    """Explicit compressed transport used by new sessions."""

    name = "driver-compressed"


class FakeCompressedTransport:
    """Deterministic compressed transport for tests."""

    name = "fake-compressed"

    def __init__(self, frames: list[bytes] | None = None, *, format: str = "jpeg") -> None:
        self.frames = list(frames or [b"\xff\xd8\xfffake-jpeg"])
        self.format = format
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
            "format": getattr(self.transport, "format", "png"),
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
                transport=transport or CompressedFrameTransport(),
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


class DesktopFrameHub:
    """Binary frame fan-out with bounded per-viewer queues.

    The newest frame is always kept; a slow viewer loses the oldest queued
    frame instead of growing memory or blocking the host.
    """

    def __init__(self, *, queue_size: int = 4, max_frame_bytes: int = 2_000_000) -> None:
        self.queue_size = max(1, int(queue_size or 4))
        self.max_frame_bytes = max(1024, int(max_frame_bytes or 2_000_000))
        self._viewers: dict[str, set[Any]] = {}
        self._latest: dict[str, bytes] = {}
        self._seq: dict[str, int] = {}
        self._dropped: dict[str, int] = {}
        self._lock = threading.RLock()

    def subscribe(self, session_id: str) -> Any:
        import asyncio

        queue: Any = asyncio.Queue(maxsize=self.queue_size)
        with self._lock:
            self._viewers.setdefault(str(session_id), set()).add(queue)
            latest = self._latest.get(str(session_id))
        if latest is not None:
            queue.put_nowait(latest)
        return queue

    def unsubscribe(self, session_id: str, queue: Any) -> None:
        with self._lock:
            viewers = self._viewers.get(str(session_id))
            if viewers is not None:
                viewers.discard(queue)
                if not viewers:
                    self._viewers.pop(str(session_id), None)

    def publish(self, session_id: str, frame: bytes) -> dict[str, Any]:
        payload = bytes(frame or b"")
        if not payload:
            raise RemoteDesktopError("frame is empty")
        if len(payload) > self.max_frame_bytes:
            raise RemoteDesktopError("frame is too large")
        key = str(session_id)
        with self._lock:
            self._latest[key] = payload
            self._seq[key] = self._seq.get(key, 0) + 1
            seq = self._seq[key]
            viewers = list(self._viewers.get(key) or ())
            dropped = 0
            for queue in viewers:
                while queue.full():
                    try:
                        queue.get_nowait()
                        dropped += 1
                    except Exception:  # noqa: BLE001
                        break
                try:
                    queue.put_nowait(payload)
                except Exception:  # noqa: BLE001 - a closing viewer
                    continue
            self._dropped[key] = self._dropped.get(key, 0) + dropped
        return {
            "seq": seq,
            "bytes": len(payload),
            "viewers": len(viewers),
            "dropped": dropped,
        }

    def latest(self, session_id: str) -> bytes | None:
        with self._lock:
            return self._latest.get(str(session_id))

    def stats(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            return {
                "seq": self._seq.get(str(session_id), 0),
                "dropped": self._dropped.get(str(session_id), 0),
                "viewers": len(self._viewers.get(str(session_id)) or ()),
            }

    def reset_for_tests(self) -> None:
        with self._lock:
            self._viewers.clear()
            self._latest.clear()
            self._seq.clear()
            self._dropped.clear()


gateway = RemoteDesktopGateway()
desktop_hub = DesktopFrameHub()


__all__ = [
    "DesktopFrameHub",
    "CompressedFrameTransport",
    "DriverFrameTransport",
    "FakeCompressedTransport",
    "FakeStreamTransport",
    "FramePacer",
    "RemoteDesktopError",
    "RemoteDesktopGateway",
    "StreamSession",
    "StreamTransport",
    "compress_frame",
    "desktop_hub",
    "gateway",
]
