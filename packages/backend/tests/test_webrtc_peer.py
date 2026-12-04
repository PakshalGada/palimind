"""Real aiortc peer negotiation and the deterministic fake peer."""

from __future__ import annotations

import asyncio
import io

import pytest

from palimind.agents import remote_relay, webrtc_peer


def _png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (160, 96), (20, 80, 160)).save(out, format="PNG")
    return out.getvalue()


def test_fake_peer_contract() -> None:
    peer = webrtc_peer.FakePeer(width=160, height=96)
    offer = asyncio.run(peer.start_offer())
    assert "VP8/90000" in offer["sdp"]
    assert offer["ice"]
    asyncio.run(peer.set_answer("answer"))
    asyncio.run(peer.add_ice(offer["ice"][0]))
    assert peer.push_image(_png())["frames"] == 1
    assert peer.status()["connection"] == "connected"
    peer.close()
    assert peer.closed is True


@pytest.mark.skipif(not webrtc_peer.aiortc_available(), reason="aiortc not installed")
def test_aiortc_offer_answer_ice_and_video_track() -> None:
    from aiortc import RTCIceCandidate, RTCPeerConnection, RTCSessionDescription

    async def scenario():
        server = webrtc_peer.AioRTCPeer(width=160, height=96, fps=10)
        offer = await server.start_offer()
        assert "m=video" in offer["sdp"]
        assert "VP8/90000" in offer["sdp"]

        client = RTCPeerConnection()
        client_candidates = []

        @client.on("icecandidate")
        def _on_candidate(candidate):
            if candidate is not None:
                client_candidates.append(candidate)

        await client.setRemoteDescription(
            RTCSessionDescription(sdp=offer["sdp"], type="offer")
        )
        answer = await client.createAnswer()
        await client.setLocalDescription(answer)
        await server.set_answer(client.localDescription.sdp)

        for candidate in offer["ice"]:
            await client.addIceCandidate(
                RTCIceCandidate(
                    component=candidate["component"],
                    foundation=candidate["foundation"],
                    ip=candidate["ip"],
                    port=candidate["port"],
                    priority=candidate["priority"],
                    protocol=candidate["protocol"],
                    type=candidate["type"],
                    sdpMid=candidate["sdpMid"],
                    sdpMLineIndex=candidate["sdpMLineIndex"],
                )
            )
        for candidate in client_candidates:
            await server.add_ice(
                {
                    "component": candidate.component,
                    "foundation": candidate.foundation,
                    "ip": candidate.ip,
                    "port": candidate.port,
                    "priority": candidate.priority,
                    "protocol": candidate.protocol,
                    "type": candidate.type,
                    "sdpMid": candidate.sdpMid,
                    "sdpMLineIndex": candidate.sdpMLineIndex,
                }
            )

        for _ in range(100):
            if client.connectionState == "connected":
                break
            await asyncio.sleep(0.05)
        assert client.connectionState == "connected"
        assert server.status()["connection"] == "connected"

        pushed = server.push_image(_png())
        assert pushed["frames"] == 1
        assert server.status()["frames"] == 1
        server.close()
        await client.close()

    asyncio.run(scenario())


def test_peer_api_with_fake_peer(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    remote_relay.relay.sessions.clear()
    monkeypatch.setattr(webrtc_peer, "AioRTCPeer", webrtc_peer.FakePeer)

    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "peer-agent",
                "display_name": "Peer",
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
            f"/api/remote/v1/relay/session/{session_id}/peer/start",
            json={"width": 160, "height": 96},
            headers=headers,
        )
        assert started.status_code == 200
        offer = started.json()["peer"]
        assert "VP8/90000" in offer["sdp"]

        answered = client.post(
            f"/api/remote/v1/relay/session/{session_id}/peer/answer",
            json={"sdp": "answer-sdp"},
            headers=headers,
        )
        assert answered.status_code == 200
        for candidate in offer["ice"]:
            added = client.post(
                f"/api/remote/v1/relay/session/{session_id}/peer/ice",
                json=candidate,
                headers=headers,
            )
            assert added.status_code == 200

        frame = client.post(
            f"/api/remote/v1/relay/session/{session_id}/peer/frame",
            content=_png(),
            headers=headers,
        )
        assert frame.status_code == 200
        assert frame.json()["track"]["frames"] == 1

        status = client.get(
            f"/api/remote/v1/relay/session/{session_id}/peer/status",
            headers=headers,
        )
        assert status.status_code == 200
        assert status.json()["peer"]["connection"] == "connected"

    remote_relay.relay.sessions.clear()
