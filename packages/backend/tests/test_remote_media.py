"""Codec-backed desktop media track and video signaling."""

from __future__ import annotations

import io
from pathlib import Path

from palimind.agents import remote_media


def _png(color: tuple[int, int, int] = (20, 80, 160)) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (160, 96), color).save(out, format="PNG")
    return out.getvalue()


def test_pyav_encodes_vp8_and_h264_packets() -> None:
    image = _png()
    for codec in ("vp8", "h264"):
        encoder = remote_media.PyAVEncoder(codec, width=160, height=96, fps=10)
        packets = encoder.encode(image)
        assert packets
        assert packets[0].codec == codec
        assert packets[0].data
        assert packets[0].seq >= 1
        encoder.close()


def test_codec_from_sdp() -> None:
    assert remote_media.codec_from_sdp("a=rtpmap:96 VP8/90000") == "vp8"
    assert remote_media.codec_from_sdp("a=rtpmap:102 H264/90000") == "h264"
    assert remote_media.codec_from_sdp("a=rtpmap:0 PCMU/8000") == ""


def test_fake_encoder_contract() -> None:
    encoder = remote_media.FakeVideoEncoder("vp8", packets=2)
    packets = encoder.encode(b"image")
    assert [item.seq for item in packets] == [1, 2]
    assert all(item.codec == "vp8" for item in packets)
    assert encoder.calls == [5]


def _client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    monkeypatch.delenv("PALIMIND_WEBRTC_RELAY_URL", raising=False)
    from palimind.agents import remote_relay

    remote_relay.relay.sessions.clear()
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    return TestClient(server.app)


def test_video_signaling_start_and_packets(tmp_path, monkeypatch) -> None:
    import palimind.agents.remote_media as media

    monkeypatch.setattr(
        media,
        "make_encoder",
        lambda codec, **kwargs: media.FakeVideoEncoder(codec, width=160, height=96),
    )
    client = _client(tmp_path, monkeypatch)
    with client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "video-agent",
                "display_name": "Video",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        session = client.post(
            "/api/remote/v1/relay/session",
            json={"agent_id": agent["id"], "transport": "http"},
        ).json()["session"]
        session_id = session["session_id"]
        headers = {"X-PaliMind-Relay-Token": session["token"]}

        offer = client.post(
            f"/api/remote/v1/relay/session/{session_id}/offer",
            json={"sdp": "m=video 9 UDP/TLS/RTP/SAVPF 96\r\na=rtpmap:96 VP8/90000\r\n"},
            headers=headers,
        )
        assert offer.status_code == 200

        started = client.post(
            f"/api/remote/v1/relay/session/{session_id}/video/start",
            json={"codec": "vp8", "width": 160, "height": 96, "fps": 10},
            headers=headers,
        )
        assert started.status_code == 200
        assert started.json()["video"]["codec"] == "vp8"

        frame = client.post(
            f"/api/remote/v1/relay/session/{session_id}/video/frame",
            content=_png(),
            headers=headers,
        )
        assert frame.status_code == 200
        packets = frame.json()["packets"]
        assert packets and packets[0]["codec"] == "vp8"

        listed = client.get(
            f"/api/remote/v1/relay/session/{session_id}/video/packets?since=0",
            headers=headers,
        ).json()["packets"]
        assert listed[0]["seq"] == packets[0]["seq"]


def test_gateway_video_track_lifecycle() -> None:
    from palimind.agents import remote_relay

    gateway = remote_relay.RelayGateway()
    session = gateway.create(agent_id="a", member="bob", role="view", transport="http")
    encoder = remote_media.FakeVideoEncoder("h264", packets=1)
    started = gateway.start_video(session["session_id"], codec="h264", encoder=encoder)
    assert started["codec"] == "h264"
    packets = gateway.encode_video(session["session_id"], b"image")
    assert packets[0]["codec"] == "h264"
    assert gateway.video_since(session["session_id"], 0)
    gateway.close(session["session_id"])
    assert encoder.closed is True
