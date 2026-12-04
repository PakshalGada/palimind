"""Remote host/Team API contract tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.agent_os.store import schema as schema_store
from palimind.storage import state_store


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    state_store._initialised.clear()
    schema_store.reset_for_tests()

    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as test_client:
        yield test_client

    schema_store.reset_for_tests()
    state_store._initialised.clear()


def _agent(client, name: str = "remote-agent") -> dict:
    return client.post(
        "/api/v2/agents",
        json={
            "name": name,
            "display_name": name.title(),
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": ["custom"]},
        },
    ).json()["agent"]


def test_capabilities_and_version_negotiation(client) -> None:
    payload = client.get("/api/remote/v1/capabilities").json()
    assert payload["protocol"] == "palimind-remote"
    assert payload["version"] == "1.0"
    assert "sessions" in payload["capabilities"]
    assert payload["stream"] == "/api/remote/v1/events"

    selected = client.get(
        "/api/remote/v1/capabilities?capabilities=agents,sessions,telepathy"
    ).json()
    assert selected["supported"] == ["agents", "sessions"]
    assert selected["unsupported"] == ["telepathy"]

    bad = client.get(
        "/api/remote/v1/capabilities", headers={"X-PaliMind-Remote-Version": "2.0"}
    )
    assert bad.status_code == 400


def test_remote_roles_none_view_chat_manage(client) -> None:
    agent = _agent(client, "role-agent")
    owner_headers = {}
    member = {"X-PaliMind-Member": "bob"}

    changed = client.put(
        f"/api/remote/v1/agents/{agent['id']}/roles",
        json={"roles": {"bob": "view", "carol": "none"}},
        headers=owner_headers,
    )
    assert changed.status_code == 200
    assert changed.json()["roles"]["bob"] == "view"

    listed = client.get("/api/remote/v1/agents", headers=member).json()["agents"]
    assert [item["id"] for item in listed] == [agent["id"]]
    unknown = client.get(
        "/api/remote/v1/agents", headers={"X-PaliMind-Member": "eve"}
    ).json()["agents"]
    assert unknown == []

    status = client.get(f"/api/remote/v1/agents/{agent['id']}/status", headers=member)
    assert status.status_code == 200
    assert status.json()["role"] == "view"

    session = client.post(
        f"/api/remote/v1/agents/{agent['id']}/sessions",
        json={"title": "Bob chat"},
        headers=member,
    )
    assert session.status_code == 403
    blocked = client.post(
        f"/api/remote/v1/agents/{agent['id']}/sessions",
        json={"title": "Carol chat"},
        headers={"X-PaliMind-Member": "carol"},
    )
    assert blocked.status_code == 403

    client.put(
        f"/api/remote/v1/agents/{agent['id']}/roles",
        json={"roles": {"bob": "chat", "carol": "manage"}},
    )
    created = client.post(
        f"/api/remote/v1/agents/{agent['id']}/sessions",
        json={"title": "Bob chat"},
        headers=member,
    )
    assert created.status_code == 201
    sent = client.post(
        f"/api/remote/v1/sessions/{created.json()['session']['id']}/messages?wait=true",
        json={"text": "hello"},
        headers=member,
    )
    assert sent.status_code == 202

    forbidden_roles = client.put(
        f"/api/remote/v1/agents/{agent['id']}/roles",
        json={"roles": {"bob": "manage"}},
        headers=member,
    )
    assert forbidden_roles.status_code == 403


def test_remote_review_list_and_answer(client) -> None:
    from palimind.agent_os.services import agents as agent_service
    from palimind.agent_os.services import reviews as review_service
    from palimind.agent_os.store import runs as run_store
    from palimind.agent_os.store import threads as thread_store

    payload = _agent(client, "remote-review")
    agent = agent_service.get_agent(payload["id"])
    thread = thread_store.create_thread(agent.id, title="Review")
    run = run_store.create_run(
        agent.id,
        thread_id=thread.id,
        input="ask",
        provider="fake",
        model="fake-large",
    )
    review = review_service.create_question(
        agent, run, thread, question="Which build?", options=["green", "blue"]
    )
    listed = client.get(f"/api/remote/v1/reviews?agent_id={agent.id}").json()["reviews"]
    assert [item["id"] for item in listed] == [review.id]

    client.put(
        f"/api/remote/v1/agents/{agent.id}/roles",
        json={"roles": {"viewer": "view", "manager": "manage"}},
    )
    denied = client.post(
        f"/api/remote/v1/reviews/{review.id}/answer",
        json={"answer": "green"},
        headers={"X-PaliMind-Member": "viewer"},
    )
    assert denied.status_code == 403
    answered = client.post(
        f"/api/remote/v1/reviews/{review.id}/answer",
        json={"answer": "green"},
        headers={"X-PaliMind-Member": "manager"},
    )
    assert answered.status_code == 200
    assert answered.json()["review"]["status"] == "approved"


def test_remote_agents_sessions_messages_tasks_and_events(client) -> None:
    agent = _agent(client)
    listed = client.get("/api/remote/v1/agents").json()["agents"]
    assert [item["id"] for item in listed] == [agent["id"]]

    status = client.get(f"/api/remote/v1/agents/{agent['id']}/status").json()
    assert status["status"] == "idle"
    assert status["latest_run"] is None

    session = client.post(
        f"/api/remote/v1/agents/{agent['id']}/sessions",
        json={"title": "Remote chat"},
    ).json()["session"]
    assert session["agent_id"] == agent["id"]
    sessions = client.get(f"/api/remote/v1/agents/{agent['id']}/sessions").json()["sessions"]
    assert [item["id"] for item in sessions] == [session["id"]]

    sent = client.post(
        f"/api/remote/v1/sessions/{session['id']}/messages?wait=true",
        json={"text": "Hello from the remote host"},
    )
    assert sent.status_code == 202
    body = sent.json()
    assert body["run"]["status"] == "completed"
    assert body["message"]["content"] == "Hello from the remote host"

    messages = client.get(f"/api/remote/v1/sessions/{session['id']}/messages").json()[
        "messages"
    ]
    assert messages[0]["content"] == "Hello from the remote host"
    tasks = client.get(f"/api/remote/v1/tasks?agent_id={agent['id']}").json()
    assert tasks["tasks"] == []
    reviews = client.get(f"/api/remote/v1/reviews?agent_id={agent['id']}").json()
    assert reviews["reviews"] == []

    events = client.get("/api/remote/v1/events?once=true")
    assert events.status_code == 200
    assert events.headers["content-type"].startswith("text/event-stream")
