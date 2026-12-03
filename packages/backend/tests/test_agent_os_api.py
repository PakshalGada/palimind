"""HTTP contracts for ``/api/v2``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from palimind.agent_os.domain import events
from palimind.agent_os.services import chat
from palimind.agent_os.store import schema as schema_store
from palimind.storage import state_store


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    chat.reset_for_tests()

    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as test_client:
        yield test_client

    chat.reset_for_tests()
    schema_store.reset_for_tests()
    state_store._initialised.clear()


def _payload(name: str = "api-alpha") -> dict[str, Any]:
    return {
        "name": name,
        "display_name": name.title(),
        "role": "Research analyst",
        "description": "Reads things",
        "model": {"provider": "fake", "model": "fake-large"},
        "capabilities": {"tool_packs": ["research"]},
        "policy": {"autonomy": "ask"},
    }


def test_agent_crud_routes(client) -> None:
    created = client.post("/api/v2/agents", json=_payload())
    assert created.status_code == 201
    agent_id = created.json()["agent"]["id"]
    assert created.json()["readiness"]["ready"] is True

    listed = client.get("/api/v2/agents").json()
    assert [item["id"] for item in listed["agents"]] == [agent_id]
    assert listed["agents"][0]["autonomy"] == "ask"

    fetched = client.get(f"/api/v2/agents/{agent_id}")
    assert fetched.status_code == 200
    assert fetched.json()["agent"]["name"] == "api-alpha"

    updated = client.patch(
        f"/api/v2/agents/{agent_id}",
        json={"display_name": "Renamed", "charter": {"instructions": "Be terse"}},
    )
    assert updated.status_code == 200
    assert updated.json()["agent"]["display_name"] == "Renamed"
    assert updated.json()["agent"]["charter"]["instructions"] == "Be terse"

    home = client.get(f"/api/v2/agents/{agent_id}/home")
    assert home.status_code == 200
    assert home.json()["agent"]["id"] == agent_id
    assert home.json()["capabilities"]["tools"]

    assert client.post(f"/api/v2/agents/{agent_id}/archive").status_code == 200
    assert client.get("/api/v2/agents").json()["agents"] == []
    assert client.get("/api/v2/agents?include_archived=true").json()["agents"]
    assert client.post(f"/api/v2/agents/{agent_id}/restore").status_code == 200

    assert client.delete(f"/api/v2/agents/{agent_id}").json()["deleted"] is True
    assert client.get(f"/api/v2/agents/{agent_id}").status_code == 404


def test_duplicate_agent_name_is_a_conflict(client) -> None:
    assert client.post("/api/v2/agents", json=_payload()).status_code == 201
    duplicate = client.post("/api/v2/agents", json=_payload())
    assert duplicate.status_code == 409


def test_thread_chat_and_stop_routes(client) -> None:
    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]

    thread = client.post(f"/api/v2/agents/{agent_id}/threads", json={"title": ""})
    assert thread.status_code == 201
    thread_id = thread.json()["thread"]["id"]

    sent = client.post(
        f"/api/v2/threads/{thread_id}/messages?wait=true", json={"text": "hello"}
    )
    assert sent.status_code == 202
    body = sent.json()
    assert body["run"]["status"] == "completed"
    assert [message["role"] for message in body["messages"]] == ["user", "assistant"]
    assert body["messages"][1]["content"] == "fake answer"

    messages = client.get(f"/api/v2/threads/{thread_id}/messages").json()
    assert messages["thread"]["id"] == thread_id
    assert len(messages["messages"]) == 2

    runs = client.get(f"/api/v2/agents/{agent_id}/runs").json()["runs"]
    assert runs and runs[0]["status"] == "completed"

    stopped = client.post(f"/api/v2/runs/{body['run']['id']}/stop")
    assert stopped.status_code == 200
    assert stopped.json()["run"]["status"] in ("completed", "cancelled")


def test_agent_message_route_creates_a_thread(client) -> None:
    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]
    sent = client.post(f"/api/v2/agents/{agent_id}/messages?wait=true", json={"text": "first"})
    assert sent.status_code == 202
    thread_id = sent.json()["thread"]["id"]
    assert client.get(f"/api/v2/agents/{agent_id}/threads").json()["threads"][0]["id"] == thread_id


def test_control_room_reviews_and_agent_home_routes(client) -> None:
    from palimind.agent_os.domain.models import RunStatus
    from palimind.agent_os.engine.tools import evaluate
    from palimind.agent_os.services import reviews as review_service
    from palimind.agent_os.services.agents import get_agent
    from palimind.agent_os.store import runs as run_store
    from palimind.agent_os.store import threads as thread_store
    from palimind.agents.tools.base import Tool, ToolContext, ToolResult

    class ShellTool(Tool):
        name = "shell"
        description = "Run a command"
        permissions = ("shell",)
        timeout_s = 5

        async def run(self, ctx: ToolContext, command: str = "") -> ToolResult:
            return ToolResult(ok=True, output="ok")

    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]
    thread = thread_store.create_thread(agent_id, title="Review thread")
    run = run_store.create_run(agent_id, thread_id=thread.id, input="do the thing")
    run_store.start_run(run.id)
    agent = get_agent(agent_id)
    review = review_service.create_approval(
        agent,
        run,
        thread,
        tool="shell",
        arguments={"command": "echo hi"},
        decision=evaluate(agent, ShellTool(), {"command": "echo hi"}),
    )

    room = client.get("/api/v2/control-room")
    assert room.status_code == 200
    body = room.json()
    assert body["counts"]["needs_you"] == 1
    assert body["needs_you"][0]["id"] == review.id
    assert body["working"][0]["run_id"] == run.id

    inbox = client.get("/api/v2/inbox")
    assert inbox.json()["reviews"][0]["id"] == review.id

    approved = client.post(
        f"/api/v2/reviews/{review.id}/approve", json={"scope": "once"}
    )
    assert approved.status_code == 200
    assert approved.json()["review"]["status"] == "approved"
    assert client.get("/api/v2/control-room").json()["counts"]["needs_you"] == 0

    run_store.finish_run(run.id, status=RunStatus.COMPLETED, output="A short result")
    home = client.get(f"/api/v2/agents/{agent_id}/home").json()
    assert home["outcomes"][0]["run_id"] == run.id
    assert home["outcomes"][0]["summary"] == "A short result"
    assert home["workspace"]["root"]


def test_question_answer_route(client) -> None:
    from palimind.agent_os.domain.models import ReviewKind
    from palimind.agent_os.services import reviews as review_service
    from palimind.agent_os.store import reviews as review_store
    from palimind.agent_os.store import runs as run_store
    from palimind.agent_os.store import threads as thread_store

    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]
    thread = thread_store.create_thread(agent_id)
    run = run_store.create_run(agent_id, thread_id=thread.id, input="ask")
    from palimind.agent_os.services.agents import get_agent

    review = review_service.create_question(
        get_agent(agent_id), run, thread, question="Which folder?", options=["papers", "notes"]
    )
    assert review.kind is ReviewKind.QUESTION
    answered = client.post(
        f"/api/v2/reviews/{review.id}/answer", json={"answer": "papers"}
    )
    assert answered.status_code == 200
    assert answered.json()["review"]["status"] == "approved"
    assert review_store.get_review(review.id).decision == "papers"


def test_sse_feed_replays_after_last_event_id(client) -> None:
    first = events.publish_sync("agent.created", {"agent_id": "one"})
    second = events.publish_sync("agent.updated", {"agent_id": "two"})
    assert first["event_id"] < second["event_id"]

    response = client.get(
        "/api/v2/events?once=true",
        headers={"Last-Event-ID": str(first["event_id"])},
    )
    assert response.status_code == 200
    assert "agent.updated" in response.text
    assert "agent.created" not in response.text


def test_legacy_import_is_dry_run_by_default(client, monkeypatch) -> None:
    from palimind.agent_os.compat import legacy_import
    from palimind.agents.catalog import AgentDefinition

    legacy = AgentDefinition.new("legacy-one", display_name="Legacy One")
    legacy.system_prompt = "Be careful"
    legacy.provider = "fake"
    legacy.model = "fake-large"
    monkeypatch.setattr(legacy_import, "legacy_agents", lambda: [legacy])

    dry = client.post("/api/v2/agents/import-legacy", json={"dry_run": True})
    assert dry.status_code == 200
    assert dry.json()["imported"] == 1
    assert client.get("/api/v2/agents").json()["agents"] == []

    committed = client.post("/api/v2/agents/import-legacy", json={"dry_run": False})
    assert committed.status_code == 200
    assert committed.json()["imported"] == 1
    agents = client.get("/api/v2/agents").json()["agents"]
    assert [agent["name"] for agent in agents] == ["legacy-one"]
    assert agents[0]["charter"]["instructions"] == "Be careful"

    again = client.post("/api/v2/agents/import-legacy", json={"dry_run": False})
    assert again.json()["skipped"] == 1
