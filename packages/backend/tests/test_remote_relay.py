"""Remote relay and optional account-service contracts."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.agents import remote_relay


@pytest.fixture()
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    monkeypatch.delenv("PALIMIND_WEBRTC_RELAY_URL", raising=False)
    monkeypatch.delenv("PALIMIND_ACCOUNT_SERVICE_URL", raising=False)
    monkeypatch.delenv("PALIMIND_ACCOUNT_SERVICE", raising=False)
    remote_relay.relay.sessions.clear()
    remote_relay.accounts._transport = None
    remote_relay.accounts._local = None
    yield
    remote_relay.relay.sessions.clear()
    remote_relay.accounts._transport = None
    remote_relay.accounts._local = None


@pytest.fixture()
def client(isolated):
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as test_client:
        yield test_client


def _agent(client, name: str = "relay-agent") -> dict:
    return client.post(
        "/api/v2/agents",
        json={
            "name": name,
            "display_name": name.title(),
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": ["custom"]},
        },
    ).json()["agent"]


def test_relay_gateway_http_webrtc_and_expiry(monkeypatch) -> None:
    gateway = remote_relay.RelayGateway()
    http_session = gateway.create(agent_id="a", member="bob", role="view", transport="http")
    assert http_session["transport"] == "http"
    assert http_session["token"]
    assert gateway.get(http_session["session_id"]) is not None

    try:
        gateway.create(agent_id="a", member="bob", role="view", transport="webrtc")
    except remote_relay.RelayError:
        pass
    else:  # pragma: no cover - the guard must fire
        raise AssertionError("unconfigured WebRTC relay was accepted")

    monkeypatch.setenv("PALIMIND_WEBRTC_RELAY_URL", "wss://relay.example/ws")
    monkeypatch.setenv("PALIMIND_WEBRTC_TURN_URL", "turn:turn.example:3478")
    monkeypatch.setenv("PALIMIND_WEBRTC_TURN_USER", "user")
    monkeypatch.setenv("PALIMIND_WEBRTC_TURN_PASSWORD", "pass")
    webrtc = gateway.create(agent_id="a", member="bob", role="view")
    assert webrtc["transport"] == "webrtc"
    assert webrtc["signaling_url"] == "wss://relay.example/ws"
    assert any("turn:" in url for server in webrtc["ice_servers"] for url in server["urls"])

    session = gateway.get(webrtc["session_id"])
    assert session is not None
    session.expires_at = 0
    assert gateway.get(webrtc["session_id"]) is None


def test_relay_api_access_and_transports(client, monkeypatch) -> None:
    agent = _agent(client)
    client.put(
        f"/api/remote/v1/agents/{agent['id']}/roles",
        json={"roles": {"viewer": "view", "none": "none"}},
    )
    created = client.post(
        "/api/remote/v1/relay/session",
        json={"agent_id": agent["id"], "transport": "http"},
    )
    assert created.status_code == 201
    session = created.json()["session"]
    assert session["transport"] == "http"

    view_session = client.post(
        "/api/remote/v1/relay/session",
        json={"agent_id": agent["id"], "transport": "http"},
        headers={"X-PaliMind-Member": "viewer"},
    )
    assert view_session.status_code == 201
    denied = client.post(
        "/api/remote/v1/relay/session",
        json={"agent_id": agent["id"], "transport": "http"},
        headers={"X-PaliMind-Member": "none"},
    )
    assert denied.status_code == 403
    foreign_close = client.delete(
        f"/api/remote/v1/relay/session/{view_session.json()['session']['session_id']}",
        headers={"X-PaliMind-Member": "owner2"},
    )
    assert foreign_close.status_code == 403

    webrtc = client.post(
        "/api/remote/v1/relay/session",
        json={"agent_id": agent["id"], "transport": "webrtc"},
    )
    assert webrtc.status_code == 503
    monkeypatch.setenv("PALIMIND_WEBRTC_RELAY_URL", "wss://relay.example/ws")
    webrtc = client.post(
        "/api/remote/v1/relay/session",
        json={"agent_id": agent["id"], "transport": "webrtc"},
    )
    assert webrtc.status_code == 201
    assert webrtc.json()["session"]["signaling_url"] == "wss://relay.example/ws"

    assert client.delete(f"/api/remote/v1/relay/session/{session['session_id']}").json()["closed"] is True


def test_webrtc_signaling_offer_answer_ice_and_frames(client) -> None:
    import base64

    agent = _agent(client, "signal-agent")
    created = client.post(
        "/api/remote/v1/relay/session",
        json={"agent_id": agent["id"], "transport": "http"},
    ).json()["session"]
    session_id = created["session_id"]
    token = created["token"]
    headers = {"X-PaliMind-Relay-Token": token}

    offer = client.post(
        f"/api/remote/v1/relay/session/{session_id}/offer",
        json={"sdp": "v=0\r\noffer"},
        headers=headers,
    )
    assert offer.status_code == 200
    assert client.get(f"/api/remote/v1/relay/session/{session_id}/offer", headers=headers).json()[
        "offer"
    ]["sdp"] == "v=0\r\noffer"

    answer = client.post(
        f"/api/remote/v1/relay/session/{session_id}/answer",
        json={"sdp": "v=0\r\nanswer"},
        headers=headers,
    )
    assert answer.status_code == 200
    assert "answer" in client.get(
        f"/api/remote/v1/relay/session/{session_id}/answer", headers=headers
    ).json()

    for index in range(2):
        candidate = client.post(
            f"/api/remote/v1/relay/session/{session_id}/ice",
            json={"candidate": f"candidate:{index}", "sdpMid": "0"},
            headers=headers,
        )
        assert candidate.status_code == 200
    candidates = client.get(
        f"/api/remote/v1/relay/session/{session_id}/ice?since=1", headers=headers
    ).json()["candidates"]
    assert candidates[0]["candidate"] == "candidate:1"

    posted = client.post(
        f"/api/remote/v1/relay/session/{session_id}/frame",
        content=b"frame-one",
        headers=headers,
    )
    assert posted.status_code == 200
    assert posted.json()["frame"]["seq"] == 1
    frames = client.get(
        f"/api/remote/v1/relay/session/{session_id}/frames?since=0", headers=headers
    ).json()["frames"]
    assert base64.b64decode(frames[0]["data"]) == b"frame-one"

    denied = client.get(
        f"/api/remote/v1/relay/session/{session_id}/offer",
        headers={"X-PaliMind-Relay-Token": "wrong"},
    )
    assert denied.status_code == 403


def test_webrtc_signaling_websocket_relays_between_peers(client) -> None:
    import base64

    agent = _agent(client, "socket-agent")
    created = client.post(
        "/api/remote/v1/relay/session",
        json={"agent_id": agent["id"], "transport": "http"},
    ).json()["session"]
    session_id = created["session_id"]
    token = created["token"]
    url = f"/api/remote/v1/relay/session/{session_id}/ws?relay_token={token}"

    with client.websocket_connect(url) as host:
        assert host.receive_json()["type"] == "ready"
        with client.websocket_connect(url) as viewer:
            assert viewer.receive_json()["type"] == "ready"
            host.send_json({"type": "offer", "sdp": "offer-sdp"})
            message = viewer.receive_json()
            assert message["type"] == "offer"
            assert message["sdp"] == "offer-sdp"

            viewer.send_json({"type": "answer", "sdp": "answer-sdp"})
            assert host.receive_json()["sdp"] == "answer-sdp"

            viewer.send_json({"type": "ice", "candidate": "candidate:9"})
            assert host.receive_json()["candidate"] == "candidate:9"

            host.send_json(
                {"type": "frame", "data": base64.b64encode(b"frame-ws").decode("ascii")}
            )
            frame = viewer.receive_json()
            assert frame["type"] == "frame"
            assert base64.b64decode(frame["data"]) == b"frame-ws"


def test_local_account_service_invite_redeem_validate_and_revoke(tmp_path, client) -> None:
    from palimind.agents.account_service import LocalAccountStore

    store = LocalAccountStore(tmp_path / "accounts.json")
    remote_relay.accounts._local = store
    assert client.get("/api/remote/v1/accounts/status").json()["mode"] == "local"

    invited = client.post(
        "/api/remote/v1/accounts/invite",
        json={"email": "ada@example.com", "role": "chat"},
    )
    assert invited.status_code == 201
    invite = invited.json()["invite"]
    assert invite["code"]
    assert invite["role"] == "chat"

    redeemed = client.post(
        "/api/remote/v1/accounts/redeem",
        json={"code": invite["code"], "member": "bob"},
    )
    assert redeemed.status_code == 201
    session = redeemed.json()["session"]
    assert session["member_id"] == "bob"
    assert session["role"] == "chat"
    assert session["token"]

    validated = client.post(
        "/api/remote/v1/accounts/validate", json={"token": session["token"]}
    )
    assert validated.status_code == 200
    assert validated.json()["session"]["member_id"] == "bob"
    assert "token" not in validated.json()["session"]

    again = client.post(
        "/api/remote/v1/accounts/redeem", json={"code": invite["code"]}
    )
    assert again.status_code == 409

    listing = client.get("/api/remote/v1/accounts").json()
    assert listing["mode"] == "local"
    assert "code_hash" not in str(listing)
    assert "token_hash" not in str(listing)

    assert client.post(
        "/api/remote/v1/accounts/revoke", json={"token": session["token"]}
    ).status_code == 200
    assert client.post(
        "/api/remote/v1/accounts/validate", json={"token": session["token"]}
    ).status_code == 401


def test_local_account_invite_expiry(tmp_path) -> None:
    from palimind.agents.account_service import AccountServiceError, LocalAccountStore

    clock = [1000.0]
    store = LocalAccountStore(tmp_path / "accounts.json", clock=lambda: clock[0])
    invite = store.create_invite("ada@example.com", "view", ttl_s=60)
    clock[0] += 61
    try:
        store.redeem(invite["code"])
    except AccountServiceError as exc:
        assert exc.status == 410
    else:  # pragma: no cover - the guard must fire
        raise AssertionError("expired invite was accepted")


def test_account_boundary_is_optional_and_fake(client) -> None:
    assert client.get("/api/remote/v1/accounts/status").json()["configured"] is False
    unavailable = client.post(
        "/api/remote/v1/accounts/invite", json={"email": "a@example.com", "role": "view"}
    )
    assert unavailable.status_code == 503

    fake = remote_relay.FakeAccountTransport()
    remote_relay.accounts._transport = fake
    assert client.get("/api/remote/v1/accounts/status").json()["configured"] is True
    invited = client.post(
        "/api/remote/v1/accounts/invite",
        json={"email": "a@example.com", "role": "chat"},
    )
    assert invited.status_code == 201
    assert invited.json()["invite"]["email"] == "a@example.com"
    assert fake.calls[0][0] == "invites"

    valid = client.post("/api/remote/v1/accounts/validate", json={"token": "good"})
    assert valid.status_code == 200
    assert valid.json()["session"]["valid"] is True
    denied = client.post(
        "/api/remote/v1/accounts/invite",
        json={"email": "b@example.com"},
        headers={"X-PaliMind-Member": "bob"},
    )
    assert denied.status_code == 403
