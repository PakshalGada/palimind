"""Multi-recipient delivery batching for v2."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat, mailbox
from palimind.agent_os.store import batches as batch_store
from palimind.agent_os.store import deliveries as delivery_store
from palimind.agent_os.store import schema, threads
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    state_store._initialised.clear()
    schema.reset_for_tests()
    chat.reset_for_tests()
    yield
    chat.reset_for_tests()
    schema.reset_for_tests()
    state_store._initialised.clear()


def _agent(name: str):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": ["custom"]},
        }
    )


def test_batch_waits_for_every_sibling_then_wakes_parent_once() -> None:
    parent = _agent("batch-parent")
    first = _agent("batch-first")
    second = _agent("batch-second")
    parent_thread = threads.ensure_thread(parent.id)
    batch_store.create_batch(
        "request-1",
        parent_agent_id=parent.id,
        parent_thread_id=parent_thread.id,
    )
    one = delivery_store.create(first.id, text="work one")
    two = delivery_store.create(second.id, text="work two")
    for delivery in (one, two):
        batch_store.set_request(
            delivery["id"],
            "request-1",
            parent_agent_id=parent.id,
            parent_thread_id=parent_thread.id,
        )

    delivery_store.mark_terminal(one["id"], "completed", answer="first answer")
    assert mailbox.on_delivery_terminal(one["id"]) is None
    assert batch_store.get_batch("request-1")["status"] == "waiting"
    assert not any(
        "[Batched replies]" in message.content
        for message in chat.messages(thread_id=parent_thread.id)
    )

    delivery_store.mark_terminal(two["id"], "completed", answer="second answer")
    result = mailbox.on_delivery_terminal(two["id"])
    assert result is not None
    assert "first answer" in result["text"]
    assert "second answer" in result["text"]
    assert batch_store.get_batch("request-1")["status"] == "aggregated"
    assert any(
        "[Batched replies]" in message.content
        for message in chat.messages(thread_id=parent_thread.id)
    )
    # A duplicate terminal notification cannot start a second parent turn.
    assert mailbox.on_delivery_terminal(two["id"]) is None
    assert (
        sum(
            1
            for message in chat.messages(thread_id=parent_thread.id)
            if "[Batched replies]" in message.content
        )
        == 1
    )


def test_multi_recipient_api(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "api-home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    state_store._initialised.clear()
    schema.reset_for_tests()
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as client:
        parent = client.post(
            "/api/v2/agents",
            json={
                "name": "api-batch-parent",
                "display_name": "Parent",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        first = client.post(
            "/api/v2/agents",
            json={
                "name": "api-batch-first",
                "display_name": "First",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        second = client.post(
            "/api/v2/agents",
            json={
                "name": "api-batch-second",
                "display_name": "Second",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        sent = client.post(
            "/api/v2/messages/multi",
            json={
                "request_id": "api-request",
                "parent_agent_id": parent["id"],
                "recipients": [
                    {"agent_id": first["id"], "text": "one"},
                    {"agent_id": second["id"], "text": "two"},
                ],
            },
        )
        assert sent.status_code == 202
        assert len(sent.json()["deliveries"]) == 2
        status = client.get("/api/v2/messages/multi/api-request").json()
        assert status["batch"]["request_id"] == "api-request"
        assert len(status["deliveries"]) == 2


def test_batch_failure_still_wakes_parent() -> None:
    parent = _agent("batch-fail-parent")
    first = _agent("batch-fail-first")
    second = _agent("batch-fail-second")
    parent_thread = threads.ensure_thread(parent.id)
    batch_store.create_batch(
        "request-2",
        parent_agent_id=parent.id,
        parent_thread_id=parent_thread.id,
    )
    one = delivery_store.create(first.id, text="work one")
    two = delivery_store.create(second.id, text="work two")
    for delivery in (one, two):
        batch_store.set_request(
            delivery["id"],
            "request-2",
            parent_agent_id=parent.id,
            parent_thread_id=parent_thread.id,
        )
    delivery_store.mark_terminal(one["id"], "failed", error="boom")
    delivery_store.mark_terminal(two["id"], "completed", answer="ok")
    result = mailbox.on_delivery_terminal(two["id"])
    assert result is not None
    assert "failed" in result["text"]
    assert "boom" in result["text"]
