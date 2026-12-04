"""Remote desktop streaming gateway and API contracts."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.agents import remote_desktop


@pytest.fixture()
def gateway():
    remote_desktop.gateway.reset_for_tests()
    yield remote_desktop.gateway
    remote_desktop.gateway.reset_for_tests()


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    monkeypatch.setenv("PALIMIND_DESKTOP_DRIVER", "fake")
    monkeypatch.setattr("palimind.settings.DESKTOP_ENABLE", True)
    remote_desktop.gateway.reset_for_tests()

    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as test_client:
        yield test_client

    remote_desktop.gateway.reset_for_tests()


def _agent(client, name: str = "screen-agent") -> dict:
    return client.post(
        "/api/v2/agents",
        json={
            "name": name,
            "display_name": name.title(),
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": ["custom"]},
        },
    ).json()["agent"]


def test_gateway_start_frame_stop_and_limit(gateway) -> None:
    transport = remote_desktop.FakeStreamTransport([b"one", b"two"])
    session = gateway.start("agent-1", transport=transport, actor="bob")
    assert session["status"] == "active"
    assert gateway.capture(session["id"]) == b"one"
    assert gateway.capture(session["id"]) == b"two"
    assert gateway.list_sessions("agent-1")[0]["last_frame_at"] > 0

    stopped = gateway.stop(session["id"])
    assert stopped["status"] == "stopped"
    assert gateway.capture(session["id"]) is None
    assert transport.closed is True

    for index in range(gateway.max_sessions):
        gateway.start(f"limit-{index}", transport=remote_desktop.FakeStreamTransport())
    with pytest.raises(remote_desktop.RemoteDesktopError):
        gateway.start("too-many", transport=remote_desktop.FakeStreamTransport())


def test_remote_desktop_api_start_frame_stop(client, monkeypatch) -> None:
    from palimind.agents import remote_desktop as stream_module

    monkeypatch.setattr(
        stream_module,
        "DriverFrameTransport",
        lambda: stream_module.FakeStreamTransport([b"\x89PNG\r\n\x1a\nframe"]),
    )
    agent = _agent(client, "screen-api")
    client.put(
        f"/api/remote/v1/agents/{agent['id']}/roles",
        json={"roles": {"viewer": "view", "operator": "manage"}},
    )

    created = client.post(f"/api/remote/v1/agents/{agent['id']}/desktop/stream")
    assert created.status_code == 201
    session = created.json()["session"]
    assert session["transport"] == "fake"

    viewer_start = client.post(
        f"/api/remote/v1/agents/{agent['id']}/desktop/stream",
        headers={"X-PaliMind-Member": "viewer"},
    )
    assert viewer_start.status_code == 403
    operator_start = client.post(
        f"/api/remote/v1/agents/{agent['id']}/desktop/stream",
        headers={"X-PaliMind-Member": "operator"},
    )
    assert operator_start.status_code == 201

    frame = client.get(f"/api/remote/v1/desktop/stream/{session['id']}/frame")
    assert frame.status_code == 200
    assert frame.headers["content-type"] == "image/png"
    assert frame.content.endswith(b"frame")
    view_frame = client.get(
        f"/api/remote/v1/desktop/stream/{session['id']}/frame",
        headers={"X-PaliMind-Member": "viewer"},
    )
    assert view_frame.status_code == 200

    stopped = client.delete(f"/api/remote/v1/desktop/stream/{session['id']}")
    assert stopped.status_code == 200
    assert stopped.json()["session"]["status"] == "stopped"
    assert client.get(f"/api/remote/v1/desktop/stream/{session['id']}/frame").status_code == 204


def test_desktop_frame_hub_backpressure_and_limits(gateway) -> None:
    from palimind.agents import remote_desktop as module

    hub = module.DesktopFrameHub(queue_size=2)
    queue = hub.subscribe("s1")
    for index in range(5):
        hub.publish("s1", f"frame-{index}".encode())
    assert queue.qsize() == 2
    stats = hub.stats("s1")
    assert stats["seq"] == 5
    assert stats["dropped"] == 3
    assert hub.latest("s1") == b"frame-4"
    hub.unsubscribe("s1", queue)
    try:
        hub.publish("s1", b"x" * (hub.max_frame_bytes + 1))
    except module.RemoteDesktopError:
        pass
    else:  # pragma: no cover - the guard must fire
        raise AssertionError("oversized frame was accepted")


def test_binary_desktop_websocket_host_and_viewer(client) -> None:
    agent = _agent(client, "binary-screen")
    client.put(
        f"/api/remote/v1/agents/{agent['id']}/roles",
        json={"roles": {"viewer": "view"}},
    )
    session = client.post(
        f"/api/remote/v1/agents/{agent['id']}/desktop/stream"
    ).json()["session"]
    session_id = session["id"]

    with client.websocket_connect(
        f"/api/remote/v1/desktop/stream/{session_id}/ws?mode=host"
    ) as host:
        assert host.receive_json()["mode"] == "host"
        with client.websocket_connect(
            f"/api/remote/v1/desktop/stream/{session_id}/ws?mode=viewer&member=viewer"
        ) as viewer:
            assert viewer.receive_json()["mode"] == "viewer"
            host.send_bytes(b"png-one")
            ack = host.receive_json()
            assert ack["type"] == "frame"
            assert ack["seq"] == 1
            frame = viewer.receive()
            assert frame["bytes"] == b"png-one"

    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(
            f"/api/remote/v1/desktop/stream/{session_id}/ws?mode=host&member=viewer"
        ):
            pass


def test_remote_desktop_disabled_returns_503(client, monkeypatch) -> None:
    monkeypatch.setattr("palimind.settings.DESKTOP_ENABLE", False)
    agent = _agent(client, "screen-off")
    response = client.post(f"/api/remote/v1/agents/{agent['id']}/desktop/stream")
    assert response.status_code == 503
