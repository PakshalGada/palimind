"""Bundled MJPEG/PCM media engine for remote sessions."""

from __future__ import annotations

import io
import struct
import wave
from pathlib import Path

import pytest

from palimind.agent_os.store import schema
from palimind.agents import media_engine
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    state_store._initialised.clear()
    schema.reset_for_tests()
    yield
    schema.reset_for_tests()
    state_store._initialised.clear()


def _png(color: tuple[int, int, int] = (200, 30, 30)) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (32, 18), color).save(out, format="PNG")
    return out.getvalue()


def test_mjpeg_track_transcodes_and_exposes_latest() -> None:
    track = media_engine.MjpegVideoTrack(quality=80)
    pushed = track.push(_png())
    assert pushed["seq"] == 1
    assert pushed["content_type"] == "image/jpeg"
    assert pushed["bytes"] > 0
    frame = track.latest()
    assert frame is not None
    assert frame.data[:2] == b"\xff\xd8"
    part = frame.part()
    assert part.startswith(b"--palimindframe\r\n")
    assert b"Content-Type: image/jpeg" in part
    assert b"Content-Length:" in part
    assert part.endswith(b"\r\n")


def test_mjpeg_wait_and_stream_are_ordered_and_bounded() -> None:
    track = media_engine.MjpegVideoTrack()
    assert track.wait_next(0, timeout=0.01) is None
    track.push(_png((1, 2, 3)))
    second = track.push(_png((4, 5, 6)))
    assert second["seq"] == 2
    first_wait = track.wait_next(0, timeout=0.01)
    assert first_wait is not None and first_wait.seq == 1
    next_wait = track.wait_next(1, timeout=0.01)
    assert next_wait is not None and next_wait.seq == 2
    assert track.wait_next(2, timeout=0.01) is None
    chunks = track.stream(after=1, timeout=0.01)
    chunk = next(chunks)
    assert b"Content-Length:" in chunk
    track.close()
    assert track.status()["closed"] is True


def test_engine_isolates_sessions_and_closes_tracks() -> None:
    engine = media_engine.BundledMediaEngine(max_tracks=2)
    one = engine.push_video("session-a", _png())
    two = engine.push_video("session-b", _png())
    assert one["seq"] == 1 and two["seq"] == 1
    status = engine.status("session-a")
    assert status["engine"] == "bundled"
    assert status["video"]["seq"] == 1
    assert status["audio"] is None
    assert engine.close("session-a") is True
    assert engine.status("session-a")["video"] is None
    assert engine.close("session-a") is False
    engine.close_all()
    assert engine.status("session-b")["video"] is None


def test_engine_rejects_empty_and_oversized_frames() -> None:
    engine = media_engine.BundledMediaEngine()
    with pytest.raises(media_engine.MediaEngineError, match="empty"):
        engine.push_video("s", b"")
    with pytest.raises(media_engine.MediaEngineError, match="too large"):
        engine.push_video("s", b"\xff\xd8" + b"x" * (media_engine.MAX_FRAME_BYTES + 1))
    with pytest.raises(media_engine.MediaEngineError, match="unsupported"):
        engine.push_video("s", b"not an image")


def test_pcm_tone_is_deterministic_and_has_a_valid_wav_header() -> None:
    track = media_engine.PcmToneTrack(frequency=440.0, volume=0.2)
    first = track.pcm(0.1)
    again = track.pcm(0.1)
    assert first == again
    assert len(first) == int(track.sample_rate * 0.1) * 2
    sample = struct.unpack("<h", first[:2])[0]
    assert -32768 <= sample <= 32767
    chunks = list(track.chunks(0.1, chunk_ms=20))
    assert b"".join(chunks) == first
    assert all(len(chunk) == 640 for chunk in chunks[:-1])

    out = io.BytesIO(track.wav(0.1))
    with wave.open(out, "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2
        assert handle.getframerate() == track.sample_rate
        assert handle.getnframes() == int(track.sample_rate * 0.1)


def test_remote_media_routes_publish_and_serve(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "media-agent",
                "display_name": "Media",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        created = client.post(
            "/api/remote/v1/relay/session",
            json={"agent_id": agent["id"], "transport": "http"},
        )
        assert created.status_code == 201
        session = created.json()["session"]
        assert session["media"]["engine"] == "bundled"
        session_id = session["session_id"]

        published = client.post(
            f"/api/remote/v1/relay/session/{session_id}/media/frame",
            content=_png(),
            headers={"Content-Type": "image/png"},
        )
        assert published.status_code == 200
        assert published.json()["published"]["seq"] == 1

        status = client.get(
            f"/api/remote/v1/relay/session/{session_id}/media/status"
        )
        assert status.status_code == 200
        assert status.json()["media"]["video"]["seq"] == 1

        wav = client.get(
            f"/api/remote/v1/relay/session/{session_id}/media.wav?seconds=0.1"
        )
        assert wav.status_code == 200
        assert wav.headers["content-type"].startswith("audio/wav")
        assert wav.content[:4] == b"RIFF"

        closed = client.delete(f"/api/remote/v1/relay/session/{session_id}")
        assert closed.status_code == 200
        gone = client.get(f"/api/remote/v1/relay/session/{session_id}/media/status")
        assert gone.status_code == 404
