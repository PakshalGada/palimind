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
    remote_relay.relay.sessions.clear()
    remote_relay.accounts._transport = None
    yield
    remote_relay.relay.sessions.clear()
    remote_relay.accounts._transport = None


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
