"""v2 message reactions: add, remove and aggregate."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import NotFoundError, ValidationError
from palimind.agent_os.domain.models import Message
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat as chat_service
from palimind.agent_os.store import schema
from palimind.agent_os.store import threads as thread_store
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


def _agent(name: str = "reaction-agent"):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": ["custom"]},
        }
    )


def _message(agent_id: str) -> Message:
    thread = thread_store.ensure_thread(agent_id)
    return thread_store.append_message(
        Message(
            id=ids.message_id(),
            thread_id=thread.id,
            author_kind="agent",
            author_id=agent_id,
            role="assistant",
            content="Done.",
        )
    )


def test_reactions_aggregate_and_deduplicate() -> None:
    agent = _agent()
    message = _message(agent.id)

    first = chat_service.react(
        message.thread_id, message.id, "👍", actor_kind="user", actor_id="u1"
    )
    assert first["reactions"] == [
        {"emoji": "👍", "count": 1, "actors": [{"kind": "user", "id": "u1"}]}
    ]
    again = chat_service.react(
        message.thread_id, message.id, "👍", actor_kind="user", actor_id="u1"
    )
    assert again["reactions"][0]["count"] == 1

    both = chat_service.react(
        message.thread_id, message.id, "👍", actor_kind="agent", actor_id=agent.id
    )
    assert both["reactions"][0]["count"] == 2
    assert {actor["kind"] for actor in both["reactions"][0]["actors"]} == {
        "user",
        "agent",
    }

    removed = chat_service.unreact(
        message.thread_id, message.id, "👍", actor_kind="user", actor_id="u1"
    )
    assert removed["reactions"] == [
        {"emoji": "👍", "count": 1, "actors": [{"kind": "agent", "id": agent.id}]}
    ]


def test_reaction_rejects_missing_or_foreign_messages() -> None:
    agent = _agent("reaction-owner")
    other = _agent("reaction-other")
    message = _message(other.id)

    with pytest.raises(NotFoundError):
        chat_service.react("missing-thread", message.id, "✅")
    with pytest.raises(NotFoundError):
        owner_thread = thread_store.ensure_thread(agent.id)
        chat_service.react(owner_thread.id, message.id, "✅")
    with pytest.raises(ValidationError):
        chat_service.react(message.thread_id, message.id, "   ")


def test_reaction_api_and_agent_tool(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    import palimind.api_server as server
    from palimind.agents.task_tools import react_to_user_message

    with TestClient(server.app) as client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "api-reaction-agent",
                "display_name": "API Reaction",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        message = _message(agent["id"])
        url = f"/api/v2/threads/{message.thread_id}/messages/{message.id}/reactions"

        added = client.post(
            url, json={"emoji": "🎉", "actor_kind": "user", "actor_id": "local-user"}
        )
        assert added.status_code == 201
        assert added.json()["reactions"][0]["count"] == 1

        duplicate = client.post(
            url, json={"emoji": "🎉", "actor_kind": "user", "actor_id": "local-user"}
        )
        assert duplicate.json()["reactions"][0]["count"] == 1

        summary = client.get(url).json()
        assert summary["message_id"] == message.id
        assert summary["raw"][0]["emoji"] == "🎉"

        removed = client.delete(
            url,
            params={"emoji": "🎉", "actor_kind": "user", "actor_id": "local-user"},
        )
        assert removed.status_code == 200
        assert removed.json()["reactions"] == []

        missing = client.post(
            f"/api/v2/threads/{message.thread_id}/messages/nope/reactions",
            json={"emoji": "🎉"},
        )
        assert missing.status_code == 404

        tool = json.loads(react_to_user_message(message.id, "🔥"))
        assert tool["reactions"][0]["emoji"] == "🔥"
        assert tool["reactions"][0]["actors"][0]["kind"] in ("agent", "user")
        stored = thread_store.get_message(message.id)
        assert any(item["emoji"] == "🔥" for item in stored.reactions)
