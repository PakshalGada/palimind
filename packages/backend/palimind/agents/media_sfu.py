"""Bundled multi-viewer media relay.

One desktop producer feeds many viewer peers.  Each viewer has its own
DTLS/SRTP peer (aiortc) and a bounded frame queue; a slow viewer loses its
oldest frame instead of blocking the producer.  Fake peers keep the SFU
contract deterministic in tests.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


class SFUError(RuntimeError):
    pass


@dataclass
class SFUViewer:
    id: str
    peer: Any
    created_at: float = field(default_factory=time.time)
    frames: int = 0
    dropped: int = 0
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "created_at": self.created_at,
            "frames": self.frames,
            "dropped": self.dropped,
            "error": self.error,
            "peer": self.peer.status() if hasattr(self.peer, "status") else {},
        }


class MediaSFU:
    def __init__(self, *, max_viewers: int = 8, width: int = 1280, height: int = 720, fps: int = 15) -> None:
        self.max_viewers = max(1, int(max_viewers or 8))
        self.width = int(width or 1280)
        self.height = int(height or 720)
        self.fps = max(1, int(fps or 15))
        self.viewers: dict[str, SFUViewer] = {}
        self.frames = 0
        self.dropped = 0
        self.created_at = time.time()

    def _peer(self, peer: Any | None = None) -> Any:
        if peer is not None:
            return peer
        from palimind.agents.webrtc_peer import AioRTCPeer

        return AioRTCPeer(width=self.width, height=self.height, fps=self.fps)

    async def add_viewer(self, viewer_id: str, *, peer: Any | None = None) -> dict[str, Any]:
        key = str(viewer_id or "").strip()
        if not key:
            raise SFUError("viewer_id is required")
        if key in self.viewers:
            raise SFUError("viewer already exists")
        if len(self.viewers) >= self.max_viewers:
            raise SFUError(f"at most {self.max_viewers} viewers are supported")
        viewer = SFUViewer(id=key, peer=self._peer(peer))
        offer = await viewer.peer.start_offer()
        self.viewers[key] = viewer
        return {"viewer_id": key, **offer}

    async def set_answer(self, viewer_id: str, sdp: str) -> dict[str, Any]:
        viewer = self._get(viewer_id)
        await viewer.peer.set_answer(str(sdp or ""))
        return {"viewer_id": viewer.id, "accepted": True}

    async def add_ice(self, viewer_id: str, candidate: dict[str, Any]) -> dict[str, Any]:
        viewer = self._get(viewer_id)
        await viewer.peer.add_ice(candidate)
        return {"viewer_id": viewer.id, "added": True}

    def _get(self, viewer_id: str) -> SFUViewer:
        viewer = self.viewers.get(str(viewer_id))
        if viewer is None:
            raise SFUError("viewer not found")
        return viewer

    def publish(self, image: bytes) -> dict[str, Any]:
        payload = bytes(image or b"")
        if not payload:
            raise SFUError("frame is empty")
        self.frames += 1
        delivered = 0
        for viewer in list(self.viewers.values()):
            try:
                result = viewer.peer.push_image(payload)
                viewer.frames += 1
                if isinstance(result, dict):
                    viewer.dropped = int(result.get("dropped") or viewer.dropped)
                delivered += 1
            except Exception as exc:  # noqa: BLE001 - one viewer must not stop the rest
                viewer.error = str(exc)[:300]
                viewer.dropped += 1
                self.dropped += 1
        return {
            "seq": self.frames,
            "viewers": len(self.viewers),
            "delivered": delivered,
            "dropped": self.dropped,
        }

    def remove_viewer(self, viewer_id: str) -> bool:
        viewer = self.viewers.pop(str(viewer_id), None)
        if viewer is None:
            return False
        try:
            viewer.peer.close()
        except Exception:  # noqa: BLE001
            pass
        return True

    def status(self) -> dict[str, Any]:
        return {
            "viewers": len(self.viewers),
            "max_viewers": self.max_viewers,
            "frames": self.frames,
            "dropped": self.dropped,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "list": [viewer.to_dict() for viewer in self.viewers.values()],
        }

    def close(self) -> None:
        for viewer_id in list(self.viewers):
            self.remove_viewer(viewer_id)


__all__ = ["MediaSFU", "SFUError", "SFUViewer"]
