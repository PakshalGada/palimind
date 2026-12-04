"""Bundled, dependency-light media engine for remote sessions.

PyAV/aiortc give real VP8/H.264 and DTLS/SRTP when installed, but a remote
viewer should still get live media when those optional runtimes are missing.
This engine provides an in-process MJPEG video track and a deterministic PCM
tone track.  Both work with only Pillow (already required) and the standard
library.
"""

from __future__ import annotations

import io
import math
import struct
import threading
import time
import wave
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

MAX_FRAME_BYTES = 4 * 1024 * 1024
MAX_TRACKS = 64
VIDEO_QUEUE = 8
MJPEG_BOUNDARY = "palimindframe"


class MediaEngineError(RuntimeError):
    pass


@dataclass
class VideoFrame:
    seq: int
    data: bytes
    content_type: str = "image/jpeg"
    created_at: float = field(default_factory=time.time)

    def part(self) -> bytes:
        return (
            f"--{MJPEG_BOUNDARY}\r\n"
            f"Content-Type: {self.content_type}\r\n"
            f"Content-Length: {len(self.data)}\r\n\r\n"
        ).encode("ascii") + self.data + b"\r\n"

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "bytes": len(self.data),
            "content_type": self.content_type,
            "created_at": self.created_at,
        }


def _to_jpeg(image: bytes, quality: int = 75) -> bytes:
    data = bytes(image or b"")
    if not data:
        raise MediaEngineError("frame is empty")
    if len(data) > MAX_FRAME_BYTES:
        raise MediaEngineError("frame is too large")
    if data[:2] == b"\xff\xd8":
        return data
    try:
        from PIL import Image

        picture = Image.open(io.BytesIO(data)).convert("RGB")
        out = io.BytesIO()
        picture.save(
            out,
            format="JPEG",
            quality=max(20, min(int(quality or 75), 95)),
            optimize=True,
        )
        return out.getvalue()
    except Exception as exc:  # noqa: BLE001 - unsupported image type
        raise MediaEngineError(f"unsupported frame image: {exc}") from exc


class MjpegVideoTrack:
    """Latest-wins MJPEG track with a blocking wait for new frames."""

    kind = "video"
    format = "mjpeg"

    def __init__(self, *, quality: int = 75, queue: int = VIDEO_QUEUE) -> None:
        self.quality = max(20, min(int(quality or 75), 95))
        self._frames: deque[VideoFrame] = deque(maxlen=max(1, int(queue or VIDEO_QUEUE)))
        self._seq = 0
        self._condition = threading.Condition()
        self._closed = False

    def push(self, image: bytes) -> dict[str, Any]:
        data = _to_jpeg(image, self.quality)
        with self._condition:
            if self._closed:
                raise MediaEngineError("track is closed")
            self._seq += 1
            frame = VideoFrame(seq=self._seq, data=data)
            self._frames.append(frame)
            self._condition.notify_all()
        return {
            "seq": frame.seq,
            "bytes": len(data),
            "content_type": frame.content_type,
        }

    def latest(self) -> VideoFrame | None:
        with self._condition:
            return self._frames[-1] if self._frames else None

    def wait_next(self, after: int, timeout: float = 1.0) -> VideoFrame | None:
        deadline = time.monotonic() + max(0.0, timeout)
        with self._condition:
            while True:
                for frame in self._frames:
                    if frame.seq > after:
                        return frame
                remaining = deadline - time.monotonic()
                if remaining <= 0 or self._closed:
                    return None
                self._condition.wait(remaining)

    def stream(self, after: int = 0, timeout: float = 1.0) -> Iterator[bytes]:
        cursor = max(0, int(after))
        while True:
            frame = self.wait_next(cursor, timeout)
            if frame is None:
                if self._closed:
                    break
                continue
            cursor = frame.seq
            yield frame.part()

    def status(self) -> dict[str, Any]:
        with self._condition:
            latest = self._frames[-1].to_dict() if self._frames else None
            return {
                "kind": self.kind,
                "format": self.format,
                "seq": self._seq,
                "queued": len(self._frames),
                "closed": self._closed,
                "latest": latest,
            }

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()


class PcmToneTrack:
    """Deterministic mono 16-bit PCM tone, useful for audio channel tests."""

    kind = "audio"
    format = "pcm_s16le"
    sample_rate = 16_000
    channels = 1
    sample_width = 2

    def __init__(self, *, frequency: float = 440.0, volume: float = 0.2) -> None:
        self.frequency = float(frequency or 440.0)
        self.volume = max(0.0, min(float(volume or 0.2), 1.0))

    def pcm(self, seconds: float = 1.0) -> bytes:
        frames = max(0, int(self.sample_rate * max(0.0, min(float(seconds), 60.0))))
        amplitude = int(32767 * self.volume)
        out = bytearray()
        for index in range(frames):
            value = int(
                amplitude * math.sin(2 * math.pi * self.frequency * index / self.sample_rate)
            )
            out.extend(struct.pack("<h", max(-32768, min(value, 32767))))
        return bytes(out)

    def chunks(self, seconds: float = 1.0, *, chunk_ms: int = 20) -> Iterator[bytes]:
        data = self.pcm(seconds)
        size = max(2, int(self.sample_rate * max(5, int(chunk_ms or 20)) / 1000) * self.sample_width)
        for offset in range(0, len(data), size):
            yield data[offset : offset + size]

    def wav(self, seconds: float = 1.0) -> bytes:
        out = io.BytesIO()
        with wave.open(out, "wb") as handle:
            handle.setnchannels(self.channels)
            handle.setsampwidth(self.sample_width)
            handle.setframerate(self.sample_rate)
            handle.writeframes(self.pcm(seconds))
        return out.getvalue()

    def status(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "format": self.format,
            "sample_rate": self.sample_rate,
            "channels": self.channels,
            "sample_width": self.sample_width,
            "frequency": self.frequency,
        }

    def close(self) -> None:
        return None


class BundledMediaEngine:
    def __init__(self, *, max_tracks: int = MAX_TRACKS) -> None:
        self.max_tracks = max(1, int(max_tracks or MAX_TRACKS))
        self._video: dict[str, MjpegVideoTrack] = {}
        self._audio: dict[str, PcmToneTrack] = {}
        self._lock = threading.RLock()

    def _check_capacity(self) -> None:
        if len(self._video) + len(self._audio) >= self.max_tracks:
            raise MediaEngineError(f"at most {self.max_tracks} media tracks are supported")

    def video(self, session_id: str) -> MjpegVideoTrack:
        key = str(session_id or "").strip()
        if not key:
            raise MediaEngineError("session_id is required")
        with self._lock:
            track = self._video.get(key)
            if track is None:
                self._check_capacity()
                track = MjpegVideoTrack()
                self._video[key] = track
            return track

    def audio(self, session_id: str) -> PcmToneTrack:
        key = str(session_id or "").strip()
        if not key:
            raise MediaEngineError("session_id is required")
        with self._lock:
            track = self._audio.get(key)
            if track is None:
                self._check_capacity()
                track = PcmToneTrack()
                self._audio[key] = track
            return track

    def push_video(self, session_id: str, image: bytes) -> dict[str, Any]:
        track = self.video(session_id)
        return {"session_id": str(session_id), **track.push(image)}

    def status(self, session_id: str) -> dict[str, Any]:
        key = str(session_id or "")
        with self._lock:
            video = self._video.get(key)
            audio = self._audio.get(key)
        return {
            "session_id": key,
            "engine": "bundled",
            "video": video.status() if video is not None else None,
            "audio": audio.status() if audio is not None else None,
        }

    def close(self, session_id: str) -> bool:
        key = str(session_id or "")
        with self._lock:
            video = self._video.pop(key, None)
            audio = self._audio.pop(key, None)
        if video is not None:
            video.close()
        if audio is not None:
            audio.close()
        return video is not None or audio is not None

    def close_all(self) -> None:
        with self._lock:
            keys = set(self._video) | set(self._audio)
        for key in keys:
            self.close(key)


engine = BundledMediaEngine()


__all__ = [
    "BundledMediaEngine",
    "MJPEG_BOUNDARY",
    "MAX_FRAME_BYTES",
    "MediaEngineError",
    "MjpegVideoTrack",
    "PcmToneTrack",
    "VideoFrame",
    "engine",
]
