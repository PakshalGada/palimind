"""Real DTLS/SRTP peer behind the remote relay.

aiortc owns the peer connection, ICE, DTLS and SRTP.  PaliMind feeds it
captured desktop images as a video track; aiortc negotiates and encodes the
media.  The module is import-safe when aiortc is absent: callers get a clear
install hint and tests can use ``FakePeer``.
"""

from __future__ import annotations

import asyncio
import io
import time
from fractions import Fraction
from typing import Any


class PeerError(RuntimeError):
    pass


def aiortc_available() -> bool:
    try:
        import aiortc  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def _candidate_json(candidate: Any) -> dict[str, Any]:
    return {
        "candidate": getattr(candidate, "candidate", ""),
        "sdpMid": getattr(candidate, "sdpMid", None),
        "sdpMLineIndex": getattr(candidate, "sdpMLineIndex", None),
        "foundation": getattr(candidate, "foundation", ""),
        "component": getattr(candidate, "component", 0),
        "protocol": getattr(candidate, "protocol", ""),
        "priority": getattr(candidate, "priority", 0),
        "ip": getattr(candidate, "ip", ""),
        "port": getattr(candidate, "port", 0),
        "type": getattr(candidate, "type", ""),
    }


def _make_track_class() -> Any:
    from aiortc import MediaStreamTrack

    class QueueVideoTrack(MediaStreamTrack):
        kind = "video"

        def __init__(self) -> None:
            super().__init__()
            self.queue: asyncio.Queue = asyncio.Queue(maxsize=4)
            self.closed = False

        async def recv(self) -> Any:
            frame = await self.queue.get()
            return frame

        def push(self, frame: Any) -> None:
            while self.queue.full():
                try:
                    self.queue.get_nowait()
                except Exception:  # noqa: BLE001
                    break
            try:
                self.queue.put_nowait(frame)
            except Exception:  # noqa: BLE001
                pass

        def stop(self) -> None:
            self.closed = True
            super().stop()

    return QueueVideoTrack


class AioRTCPeer:
    def __init__(self, *, width: int = 1280, height: int = 720, fps: int = 15) -> None:
        if not aiortc_available():
            raise PeerError(
                "aiortc is not installed; install the 'webrtc' extra to use a real peer"
            )
        from aiortc import RTCPeerConnection

        self.width = int(width or 1280)
        self.height = int(height or 720)
        self.fps = max(1, int(fps or 15))
        self.pc = RTCPeerConnection()
        self.track = _make_track_class()()
        self.pc.addTrack(self.track)
        self.candidates: list[dict[str, Any]] = []
        self.frames = 0
        self.started_at = time.time()

        @self.pc.on("icecandidate")
        def _on_candidate(candidate: Any) -> None:
            if candidate is not None:
                self.candidates.append(_candidate_json(candidate))

    async def _gather(self, timeout: float = 3.0) -> None:
        if self.pc.iceGatheringState == "complete":
            return
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            if self.pc.iceGatheringState == "complete":
                return
            await asyncio.sleep(0.02)

    async def start_offer(self) -> dict[str, Any]:
        offer = await self.pc.createOffer()
        await self.pc.setLocalDescription(offer)
        await self._gather()
        return {
            "sdp": self.pc.localDescription.sdp,
            "type": self.pc.localDescription.type,
            "ice": list(self.candidates),
            "codec": "vp8",
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
        }

    async def accept_offer(self, sdp: str) -> dict[str, Any]:
        from aiortc import RTCSessionDescription

        await self.pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="offer"))
        answer = await self.pc.createAnswer()
        await self.pc.setLocalDescription(answer)
        await self._gather()
        return {
            "sdp": self.pc.localDescription.sdp,
            "type": self.pc.localDescription.type,
            "ice": list(self.candidates),
        }

    async def set_answer(self, sdp: str) -> None:
        from aiortc import RTCSessionDescription

        await self.pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="answer"))

    async def add_ice(self, candidate: dict[str, Any]) -> None:
        from aiortc import RTCIceCandidate

        await self.pc.addIceCandidate(
            RTCIceCandidate(
                component=int(candidate.get("component") or 1),
                foundation=str(candidate.get("foundation") or ""),
                ip=str(candidate.get("ip") or ""),
                port=int(candidate.get("port") or 0),
                priority=int(candidate.get("priority") or 0),
                protocol=str(candidate.get("protocol") or "udp"),
                type=str(candidate.get("type") or "host"),
                sdpMid=candidate.get("sdpMid"),
                sdpMLineIndex=candidate.get("sdpMLineIndex"),
            )
        )

    def push_image(self, image: bytes) -> dict[str, Any]:
        try:
            import av
            from PIL import Image

            picture = Image.open(io.BytesIO(image)).convert("RGB")
            if picture.size != (self.width, self.height):
                picture = picture.resize((self.width, self.height))
            frame = av.VideoFrame.from_image(picture)
            frame.pts = self.frames
            frame.time_base = Fraction(1, self.fps)
        except Exception as exc:  # noqa: BLE001
            raise PeerError(f"could not build video frame: {exc}") from exc
        self.track.push(frame)
        self.frames += 1
        return {"frames": self.frames, "width": self.width, "height": self.height}

    def status(self) -> dict[str, Any]:
        return {
            "backend": "aiortc",
            "available": True,
            "connection": str(self.pc.connectionState),
            "ice": str(self.pc.iceConnectionState),
            "signaling": str(self.pc.signalingState),
            "frames": self.frames,
            "candidates": len(self.candidates),
            "codec": "vp8",
            "width": self.width,
            "height": self.height,
        }

    def close(self) -> None:
        try:
            self.track.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            result = self.pc.close()
            if asyncio.iscoroutine(result):
                try:
                    loop = asyncio.get_running_loop()
                    loop.create_task(result)
                except RuntimeError:
                    asyncio.run(result)
        except Exception:  # noqa: BLE001
            pass


class FakePeer:
    """Deterministic peer used by tests and local demos."""

    def __init__(self, *, width: int = 320, height: int = 180, fps: int = 10) -> None:
        self.width = width
        self.height = height
        self.fps = fps
        self.offer: dict[str, Any] | None = None
        self.answer: str = ""
        self.ice: list[dict[str, Any]] = []
        self.frames: list[bytes] = []
        self.dropped = 0
        self.queue_max = 4
        self.closed = False

    async def start_offer(self) -> dict[str, Any]:
        self.offer = {
            "sdp": (
                "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
                "a=rtpmap:96 VP8/90000\r\na=sendonly\r\n"
            ),
            "type": "offer",
            "ice": [
                {
                    "candidate": "candidate:1 1 udp 1 127.0.0.1 40000 typ host",
                    "sdpMid": "0",
                    "sdpMLineIndex": 0,
                }
            ],
            "codec": "vp8",
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
        }
        return self.offer

    async def accept_offer(self, sdp: str) -> dict[str, Any]:
        self.offer = {"sdp": sdp, "type": "offer", "ice": []}
        return {"sdp": "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\na=recvonly\r\n", "type": "answer", "ice": []}

    async def set_answer(self, sdp: str) -> None:
        self.answer = sdp

    async def add_ice(self, candidate: dict[str, Any]) -> None:
        self.ice.append(dict(candidate))

    def push_image(self, image: bytes) -> dict[str, Any]:
        self.frames.append(bytes(image))
        if len(self.frames) > self.queue_max:
            removed = len(self.frames) - self.queue_max
            self.frames = self.frames[-self.queue_max :]
            self.dropped += removed
        return {
            "frames": len(self.frames),
            "dropped": self.dropped,
            "width": self.width,
            "height": self.height,
        }

    def status(self) -> dict[str, Any]:
        return {
            "backend": "fake",
            "available": True,
            "connection": "connected" if self.answer else "new",
            "frames": len(self.frames),
            "dropped": self.dropped,
            "candidates": len(self.ice),
            "codec": "vp8",
            "width": self.width,
            "height": self.height,
        }

    def close(self) -> None:
        self.closed = True


__all__ = [
    "AioRTCPeer",
    "FakePeer",
    "PeerError",
    "aiortc_available",
]
