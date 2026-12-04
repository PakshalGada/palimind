"""Bundled multi-viewer SFU contracts."""

from __future__ import annotations

import asyncio
import io
from pathlib import Path

import pytest

from palimind.agents import media_sfu, remote_relay, webrtc_peer


def _png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (160, 96), (20, 80, 160)).save(out, format="PNG")
    return out.getvalue()


def test_sfu_fans_out_and_drops_for_slow_viewers() -> None:
    sfu = media_sfu.MediaSFU(max_viewers=3, width=160, height=96)
    peers = {name: webrtc_peer.FakePeer(width=160, height=96) for name in ("a", "b", "c")}
    for name, peer in peers.items():
        offer = asyncio.run(sfu.add_viewer(name, peer=peer))
        assert "VP8/90000" in offer["sdp"]

    for _ in range(6):
        result = sfu.publish(_png())
        assert result["delivered"] == 3
    status = sfu.status()
    assert status["frames"] == 6
    assert status["viewers"] == 3
    for viewer in status["list"]:
        assert viewer["frames"] == 6
        assert viewer["dropped"] == 2

    assert sfu.remove_viewer("b") is True
    assert sfu.status()["viewers"] == 2
    sfu.close()
    assert all(peer.closed for peer in peers.values())


def test_sfu_rejects_too_many_or_duplicate_viewers() -> None:
    sfu = media_sfu.MediaSFU(max_viewers=1)
    asyncio.run(sfu.add_viewer("one", peer=webrtc_peer.FakePeer()))
    with pytest.raises(media_sfu.SFUError):
        asyncio.run(sfu.add_viewer("one", peer=webrtc_peer.FakePeer()))
    with pytest.raises(media_sfu.SFUError):
        asyncio.run(sfu.add_viewer("two", peer=webrtc_peer.FakePeer()))


def _client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    remote_relay.relay.sessions.clear()
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    return TestClient(server.app)


def test_sfu_api_with_fake_peers(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(webrtc_peer, "AioRTCPeer", webrtc_peer.FakePeer)
    client = _client(tmp_path, monkeypatch)
    with client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "sfu-agent",
                "display_name": "SFU",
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

        started = client.post(
            f"/api/remote/v1/relay/session/{session_id}/sfu/start",
            json={"width": 160, "height": 96, "max_viewers": 2},
            headers=headers,
        )
        assert started.status_code == 200
        assert started.json()["sfu"]["sfu"]["max_viewers"] == 2

        added = client.post(
            f"/api/remote/v1/relay/session/{session_id}/sfu/viewers",
            json={"viewer_id": "v1"},
            headers=headers,
        )
        assert added.status_code == 201
        assert "VP8/90000" in added.json()["viewer"]["sdp"]

        answer = client.post(
            f"/api/remote/v1/relay/session/{session_id}/sfu/viewers/v1/answer",
            json={"sdp": "answer"},
            headers=headers,
        )
        assert answer.status_code == 200
        ice = client.post(
            f"/api/remote/v1/relay/session/{session_id}/sfu/viewers/v1/ice",
            json={"candidate": "candidate:1", "sdpMid": "0", "sdpMLineIndex": 0},
            headers=headers,
        )
        assert ice.status_code == 200

        frame = client.post(
            f"/api/remote/v1/relay/session/{session_id}/sfu/frame",
            content=_png(),
            headers=headers,
        )
        assert frame.status_code == 200
        assert frame.json()["publish"]["delivered"] == 1

        status = client.get(
            f"/api/remote/v1/relay/session/{session_id}/sfu/status",
            headers=headers,
        )
        assert status.json()["sfu"]["viewers"] == 1
        assert client.delete(
            f"/api/remote/v1/relay/session/{session_id}/sfu/viewers/v1",
            headers=headers,
        ).json()["removed"] is True
        assert client.post(
            f"/api/remote/v1/relay/session/{session_id}/sfu/stop",
            headers=headers,
        ).status_code == 200

    remote_relay.relay.sessions.clear()
