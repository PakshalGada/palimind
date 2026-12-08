"""Persistent browser host, tab sync and remote live view."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.agents import browser_profiles
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    from palimind.agent_os.services import chat
    from palimind.agent_os.store import schema as schema_store

    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    chat.reset_for_tests()
    yield
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    chat.reset_for_tests()


def test_tab_sync_persists_and_removes_closed_tabs() -> None:
    profile = browser_profiles.create_profile("Work")
    tabs = [
        {"id": "tab-a", "url": "https://example.com/a", "title": "A", "active": True},
        {"id": "tab-b", "url": "https://example.com/b", "title": "B", "active": False},
    ]
    browser_profiles.sync_tabs(profile["id"], tabs, agent_id="agent-1")
    stored = browser_profiles.list_tabs(profile_id=profile["id"], agent_id="agent-1")
    assert {item["id"] for item in stored} == {"tab-a", "tab-b"}

    browser_profiles.sync_tabs(profile["id"], [tabs[1]], agent_id="agent-1")
    stored = browser_profiles.list_tabs(profile_id=profile["id"], agent_id="agent-1")
    assert {item["id"] for item in stored} == {"tab-b"}


def _client(tmp_path: Path, monkeypatch):
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    return TestClient(server.app)


def test_remote_per_tab_frame_claim_and_control(tmp_path, monkeypatch) -> None:
    from palimind.agents.tools.browser import tool as browser_tool

    monkeypatch.setattr(
        browser_tool, "live_frame_jpeg_tab", lambda tab_id, quality=70: b"\xff\xd8\xfftab"
    )
    monkeypatch.setattr(
        browser_tool,
        "human_action_tab",
        lambda tab_id, action, payload=None: {"ok": True, "tab_id": tab_id, "action": action},
    )
    profile = browser_profiles.create_profile("Remote tabs")
    browser_profiles.sync_tabs(
        profile["id"],
        [{"id": "tab-remote", "url": "https://example.com", "title": "Remote"}],
        agent_id="agent-tab",
    )
    client = _client(tmp_path, monkeypatch)
    with client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "tab-agent",
                "display_name": "Tabs",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        client.put(
            f"/api/remote/v1/agents/{agent['id']}/roles",
            json={
                "roles": {
                    "viewer": "view",
                    "manager": "manage",
                    "manager2": "manage",
                }
            },
        )
        state = client.get(
            f"/api/remote/v1/agents/{agent['id']}/browser/tabs/tab-remote",
            headers={"X-PaliMind-Member": "viewer"},
        )
        assert state.status_code == 200
        assert state.json()["tab"]["id"] == "tab-remote"

        frame = client.get(
            f"/api/remote/v1/agents/{agent['id']}/browser/tabs/tab-remote/frame",
            headers={"X-PaliMind-Member": "viewer"},
        )
        assert frame.status_code == 200
        assert frame.content == b"\xff\xd8\xfftab"

        with client.websocket_connect(
            f"/api/remote/v1/agents/{agent['id']}/browser/tabs/tab-remote/live?member=viewer"
        ) as viewer:
            assert viewer.receive_json()["mode"] == "tab"
            assert viewer.receive()["bytes"] == b"\xff\xd8\xfftab"

        denied = client.post(
            f"/api/remote/v1/agents/{agent['id']}/browser/tabs/tab-remote/claim",
            headers={"X-PaliMind-Member": "viewer"},
        )
        assert denied.status_code == 403
        claim = client.post(
            f"/api/remote/v1/agents/{agent['id']}/browser/tabs/tab-remote/claim",
            headers={"X-PaliMind-Member": "manager"},
        )
        assert claim.status_code == 200
        conflict = client.post(
            f"/api/remote/v1/agents/{agent['id']}/browser/tabs/tab-remote/claim",
            headers={"X-PaliMind-Member": "manager2"},
        )
        assert conflict.status_code == 409
        foreign_action = client.post(
            f"/api/remote/v1/agents/{agent['id']}/browser/tabs/tab-remote/action",
            json={"action": "reload"},
            headers={"X-PaliMind-Member": "manager2"},
        )
        assert foreign_action.status_code == 403
        action = client.post(
            f"/api/remote/v1/agents/{agent['id']}/browser/tabs/tab-remote/action",
            json={"action": "reload"},
            headers={"X-PaliMind-Member": "manager"},
        )
        assert action.status_code == 200
        assert action.json()["ok"] is True
        released = client.post(
            f"/api/remote/v1/agents/{agent['id']}/browser/tabs/tab-remote/release",
            headers={"X-PaliMind-Member": "manager"},
        )
        assert released.json()["released"] is True


def test_remote_browser_state_frame_and_live_socket(tmp_path, monkeypatch) -> None:
    from palimind.agents.tools.browser import tool as browser_tool

    monkeypatch.setattr(
        browser_tool,
        "live_state",
        lambda agent_id="": {
            "open": True,
            "profile": "shared",
            "title": "Example",
            "url": "https://example.com",
            "tabs": [{"id": "tab-1", "url": "https://example.com", "title": "Example"}],
            "error": None,
        },
    )
    monkeypatch.setattr(browser_tool, "live_frame_jpeg", lambda quality=70: b"\xff\xd8\xffframe")
    client = _client(tmp_path, monkeypatch)
    with client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "browser-agent",
                "display_name": "Browser",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        client.put(
            f"/api/remote/v1/agents/{agent['id']}/roles",
            json={"roles": {"viewer": "view"}},
        )

        state = client.get(f"/api/remote/v1/agents/{agent['id']}/browser/state")
        assert state.status_code == 200
        assert state.json()["browser"]["url"] == "https://example.com"

        frame = client.get(f"/api/remote/v1/agents/{agent['id']}/browser/frame")
        assert frame.status_code == 200
        assert frame.headers["content-type"] == "image/jpeg"
        assert frame.content == b"\xff\xd8\xffframe"

        with client.websocket_connect(
            f"/api/remote/v1/agents/{agent['id']}/browser/live?member=viewer"
        ) as viewer:
            ready = viewer.receive_json()
            assert ready["mode"] == "browser"
            assert viewer.receive()["bytes"] == b"\xff\xd8\xffframe"

    from starlette.websockets import WebSocketDisconnect

    client = _client(tmp_path, monkeypatch)
    with client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "browser-denied",
                "display_name": "Denied",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                f"/api/remote/v1/agents/{agent['id']}/browser/live?member=none"
            ):
                pass
