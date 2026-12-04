"""Durable v2 deliveries: idempotency, holds, retry and recovery."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from palimind.agent_os.domain.models import RunStatus
from palimind.agent_os.engine.loop import AgentEngine
from palimind.agent_os.engine.providers.fake import ScriptedProvider
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat, work
from palimind.agent_os.store import deliveries, runs, schema, threads
from palimind.agents.providers.base import ProviderEvent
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


def _agent(name: str = "delivery-agent"):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": ["custom"]},
        }
    )


def _engine(text: str = "answer") -> AgentEngine:
    provider = ScriptedProvider([[ProviderEvent("message", {"text": text})]])
    return AgentEngine(provider_factory=lambda _pid: provider)


def test_client_message_id_is_idempotent() -> None:
    agent = _agent()
    first = asyncio.run(
        chat.send_and_wait(
            agent.id, "hello", engine=_engine("first"), client_message_id="client-1"
        )
    )
    assert first["run"].status is RunStatus.COMPLETED
    delivery = deliveries.list_deliveries(agent.id)[0]
    assert delivery["status"] == "completed"
    assert delivery["answer"] == "first"

    duplicate = chat.send_message(
        agent.id,
        "hello",
        wait=True,
        engine=_engine("ignored"),
        client_message_id="client-1",
    )
    assert duplicate["duplicate"] is True
    assert duplicate["run"].id == first["run"].id
    assert duplicate["message"].id == first["message"].id
    assert len(deliveries.list_deliveries(agent.id)) == 1
    assert len(chat.messages(thread_id=first["thread"].id)) == 2


def test_busy_agent_records_a_hold() -> None:
    from palimind.agent_os.domain.errors import ConflictError

    agent = _agent("held")
    thread = threads.ensure_thread(agent.id)
    run = runs.create_run(
        agent.id,
        thread_id=thread.id,
        input="long work",
        provider="fake",
        model="fake-large",
    )
    run.status = RunStatus.RUNNING
    runs.update_run(run)
    try:
        chat.send_message(agent.id, "second", client_message_id="blocked")
    except ConflictError:
        pass
    else:  # pragma: no cover - the guard must fire
        raise AssertionError("busy agent accepted a message")
    held = deliveries.list_deliveries(agent.id, status="queued")
    assert held and held[0]["hold_reason"] == "agent-busy"


def test_crash_recovery_marks_orphans_interrupted() -> None:
    agent = _agent("recover")
    delivery = deliveries.create(agent.id, text="work", thread_id="thread-x")
    deliveries.mark_running(delivery["id"], run_id="run-gone")
    recovered = deliveries.recover_orphans(active_run_ids=set())
    assert recovered and recovered[0]["status"] == "interrupted"
    assert "restarted" in recovered[0]["error"]


def test_retry_uses_the_same_delivery_and_counts_attempts() -> None:
    agent = _agent("retry")
    asyncio.run(chat.send_and_wait(agent.id, "try", engine=_engine("one")))
    delivery = deliveries.list_deliveries(agent.id)[0]
    deliveries.mark_terminal(delivery["id"], "failed", error="boom")

    result = asyncio.run(
        chat.retry_delivery_and_wait(delivery["id"], engine=_engine("two"))
    )
    assert result["run"].status is RunStatus.COMPLETED
    current = deliveries.get(delivery["id"])
    assert current is not None
    assert current["status"] == "completed"
    assert current["answer"] == "two"
    assert current["attempts"] >= 2


def test_task_run_creates_a_delivery() -> None:
    agent = _agent("task-delivery")
    task = work.create_task(agent.id, {"title": "Do it", "brief": "Do it now"})
    asyncio.run(work.run_task_and_wait(task["id"], engine=_engine("task answer")))
    rows = deliveries.list_deliveries(agent.id)
    assert len(rows) == 1
    assert rows[0]["task_id"] == task["id"]
    assert rows[0]["lane"] == "task"
    assert rows[0]["status"] == "completed"
    assert rows[0]["answer"] == "task answer"


def test_delivery_api_lists_and_retries(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    monkeypatch.setattr(
        "palimind.agent_os.engine.provider.get_provider",
        lambda _pid: ScriptedProvider([[ProviderEvent("message", {"text": "api answer"})]]),
    )
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "api-delivery",
                "display_name": "API",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        posted = client.post(
            f"/api/v2/agents/{agent['id']}/messages?wait=true",
            json={"text": "hello", "client_message_id": "api-1"},
        )
        assert posted.status_code == 202
        listed = client.get(f"/api/v2/deliveries?agent_id={agent['id']}").json()["deliveries"]
        assert listed[0]["status"] == "completed"
        fetched = client.get(f"/api/v2/deliveries/{listed[0]['id']}")
        assert fetched.status_code == 200
        retried = client.post(f"/api/v2/deliveries/{listed[0]['id']}/retry?wait=true")
        assert retried.status_code == 422 or retried.status_code == 400
