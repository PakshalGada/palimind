"""Codec-backed desktop media track.

PyAV encodes captured images to VP8 or H.264 packets for the relay's video
channel.  Signaling already exchanges SDP and ICE; this module adds the media
track behind that negotiation without requiring an SFU.  A fake encoder keeps
the packet contract deterministic.
"""

from __future__ import annotations

import io
import time
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, Protocol

CODECS = ("vp8", "h264")


class MediaError(RuntimeError):
    pass


@dataclass
class EncodedPacket:
    seq: int
    codec: str
    data: bytes
    key: bool
    pts: int
    created_at: float

    def to_dict(self) -> dict[str, Any]:
        import base64

        return {
            "seq": self.seq,
            "codec": self.codec,
            "key": self.key,
            "pts": self.pts,
            "created_at": self.created_at,
            "data": base64.b64encode(self.data).decode("ascii"),
        }


class VideoEncoder(Protocol):
    codec: str
    width: int
    height: int
    fps: int

    def encode(self, image: bytes) -> list[EncodedPacket]: ...

    def close(self) -> None: ...


class PyAVEncoder:
    """Encode screenshots into VP8/H.264 packets with PyAV."""

    def __init__(
        self,
        codec: str = "vp8",
        *,
        width: int = 1280,
        height: int = 720,
        fps: int = 15,
        bitrate: int = 1_500_000,
        seq_start: int = 0,
    ) -> None:
        codec = str(codec or "vp8").lower()
        if codec not in CODECS:
            raise MediaError("codec must be vp8 or h264")
        try:
            import av
        except ImportError as exc:  # pragma: no cover - PyAV is bundled in the app
            raise MediaError("PyAV is not installed") from exc
        self._av = av
        self.codec = codec
        self.width = max(16, int(width or 1280))
        self.height = max(16, int(height or 720))
        self.fps = max(1, min(int(fps or 15), 60))
        self.bitrate = max(100_000, int(bitrate or 1_500_000))
        encoder_name = "libvpx" if codec == "vp8" else "libx264"
        self._ctx = av.CodecContext.create(encoder_name, "w")
        self._ctx.width = self.width
        self._ctx.height = self.height
        self._ctx.pix_fmt = "yuv420p"
        self._ctx.time_base = Fraction(1, self.fps)
        self._ctx.framerate = self.fps
        self._ctx.bit_rate = self.bitrate
        self._ctx.max_b_frames = 0
        self._ctx.gop_size = 1
        self._ctx.options = (
            {"deadline": "realtime", "lag-in-frames": "0", "auto-alt-ref": "0"}
            if codec == "vp8"
            else {"preset": "ultrafast", "tune": "zerolatency"}
        )
        self._seq = int(seq_start)
        self._pts = 0

    def _frame(self, image: bytes) -> Any:
        from PIL import Image

        picture = Image.open(io.BytesIO(image)).convert("RGB")
        if picture.size != (self.width, self.height):
            picture = picture.resize((self.width, self.height))
        return self._av.VideoFrame.from_image(picture)

    def encode(self, image: bytes) -> list[EncodedPacket]:
        frame = self._frame(image)
        frame.pts = self._pts
        frame.time_base = Fraction(1, self.fps)
        self._pts += 1
        out: list[EncodedPacket] = []
        try:
            packets = self._ctx.encode(frame)
        except Exception as exc:  # noqa: BLE001
            raise MediaError(f"encode failed: {exc}") from exc
        for packet in packets:
            self._seq += 1
            out.append(
                EncodedPacket(
                    seq=self._seq,
                    codec=self.codec,
                    data=bytes(packet),
                    key=bool(packet.is_keyframe),
                    pts=int(packet.pts or 0),
                    created_at=time.time(),
                )
            )
        return out

    def close(self) -> None:
        try:
            self._ctx.encode(None)
        except Exception:  # noqa: BLE001
            pass


class FakeVideoEncoder:
    """Deterministic encoder used by tests."""

    def __init__(
        self,
        codec: str = "vp8",
        *,
        width: int = 320,
        height: int = 180,
        fps: int = 10,
        packets: int = 1,
    ) -> None:
        self.codec = codec
        self.width = width
        self.height = height
        self.fps = fps
        self.per_frame = max(1, int(packets or 1))
        self.seq = 0
        self.calls: list[int] = []
        self.closed = False

    def encode(self, image: bytes) -> list[EncodedPacket]:
        self.calls.append(len(image))
        out: list[EncodedPacket] = []
        for index in range(self.per_frame):
            self.seq += 1
            out.append(
                EncodedPacket(
                    seq=self.seq,
                    codec=self.codec,
                    data=f"{self.codec}-packet-{self.seq}".encode(),
                    key=index == 0 and self.seq <= self.per_frame,
                    pts=self.seq - 1,
                    created_at=time.time(),
                )
            )
        return out

    def close(self) -> None:
        self.closed = True


def make_encoder(
    codec: str = "vp8",
    *,
    width: int = 1280,
    height: int = 720,
    fps: int = 15,
    bitrate: int = 1_500_000,
    fake: bool = False,
) -> VideoEncoder:
    if fake:
        return FakeVideoEncoder(codec, width=width, height=height, fps=fps)
    return PyAVEncoder(
        codec, width=width, height=height, fps=fps, bitrate=bitrate
    )


def codec_from_sdp(sdp: str) -> str:
    text = str(sdp or "").upper()
    if "VP8/90000" in text or " VP8 " in text:
        return "vp8"
    if "H264/90000" in text or "H264" in text:
        return "h264"
    return ""


__all__ = [
    "CODECS",
    "EncodedPacket",
    "FakeVideoEncoder",
    "MediaError",
    "PyAVEncoder",
    "VideoEncoder",
    "codec_from_sdp",
    "make_encoder",
]
