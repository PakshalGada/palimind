"""Store contracts: transactions, uniqueness, ordering and schema safety."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import ConflictError, NotFoundError
from palimind.agent_os.domain.models import (
    Agent,
    Message,
    RunStatus,
)
from palimind.agent_os.services import chat
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import schema as schema_store
from palimind.agent_os.store import threads as thread_store
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    chat.reset_for_tests()
    yield
    chat.reset_for_tests()
    schema_store.reset_for_tests()
    state_store._initialised.clear()


def _agent(name: str = "alpha") -> Agent:
    return Agent.new(name=name, display_name=name.title(), provider="fake", model="fake")


def test_schema_is_idempotent_and_keeps_legacy_tables() -> None:
    conn = state_store.state_connection()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO kv(namespace, key, value, updated_at) VALUES (?, ?, ?, ?)",
            ("legacy", "kept", "yes", 1.0),
        )
        conn.commit()
    finally:
        conn.close()

    assert schema_store.schema_version() == 1
    assert schema_store.schema_version() == 1
    description = schema_store.describe()
    assert "agent_os_agents" in description["tables"]
    assert "agent_os_runs" in description["tables"]

    conn = state_store.state_connection()
    try:
        row = conn.execute(
            "SELECT value FROM kv WHERE namespace='legacy' AND key='kept'"
        ).fetchone()
        assert row["value"] == "yes"
    finally:
        conn.close()


def test_agent_crud_and_unique_name() -> None:
    created = agent_store.create_agent(_agent("alpha"))
    assert agent_store.get_agent(created.id).name == "alpha"
    assert [item.name for item in agent_store.list_agents()] == ["alpha"]

    with pytest.raises(ConflictError):
        agent_store.create_agent(_agent("alpha"))

    created.display_name = "Alpha Two"
    agent_store.update_agent(created)
    assert agent_store.get_agent(created.id).display_name == "Alpha Two"

    archived = agent_store.archive_agent(created.id)
    assert archived.archived_at
    assert agent_store.list_agents() == []
    assert agent_store.list_agents(include_archived=True)

    assert agent_store.delete_agent(created.id) is True
    assert agent_store.get_agent(created.id) is None


def test_thread_and_message_ordering() -> None:
    agent = agent_store.create_agent(_agent())
    thread = thread_store.create_thread(agent.id, title="First")
    assert thread_store.get_thread(thread.id).agent_id == agent.id
    assert thread_store.list_threads(agent.id)[0].id == thread.id

    first = Message(id=ids.message_id(), thread_id=thread.id, content="one", created_at="2026-01-01T00:00:00Z")
    second = Message(id=ids.message_id(), thread_id=thread.id, content="two", created_at="2026-01-01T00:00:01Z")
    thread_store.append_message(first)
    thread_store.append_message(second)

    messages = thread_store.list_messages(thread.id)
    assert [item.content for item in messages] == ["one", "two"]
    assert thread_store.count_messages(thread.id) == 2
    assert thread_store.latest_message(thread.id).content == "two"

    with pytest.raises(NotFoundError):
        thread_store.ensure_thread(agent.id, "thr_missing")


def test_run_transitions_and_trace() -> None:
    agent = agent_store.create_agent(_agent())
    thread = thread_store.create_thread(agent.id)
    run = run_store.create_run(agent.id, thread_id=thread.id, input="hello")
    assert run.status is RunStatus.QUEUED

    run_store.start_run(run.id)
    run_store.append_trace(run.id, {"type": "run.step", "label": "Thinking"})
    finished = run_store.finish_run(run.id, status=RunStatus.COMPLETED, output="done")

    assert finished.status is RunStatus.COMPLETED
    assert finished.output == "done"
    assert finished.started_at and finished.finished_at
    loaded = run_store.get_run(run.id)
    assert loaded.trace[-1]["label"] == "Thinking"
    assert run_store.list_runs(agent.id)[0].id == run.id
