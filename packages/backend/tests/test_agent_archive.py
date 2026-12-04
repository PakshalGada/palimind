"""Versioned v2 agent import/export, templates and secret stripping."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import memory as memory_service
from palimind.agent_os.services import triggers as trigger_service
from palimind.agent_os.store import schema
from palimind.agents import agent_archive
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    state_store._initialised.clear()
    schema.reset_for_tests()
    yield
    schema.reset_for_tests()
    state_store._initialised.clear()


def _agent(name: str = "archive-agent"):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "role": "Researcher",
            "description": "Reads things",
            "charter": {
                "instructions": "Be exact.",
                "personality": "Calm",
                "success_criteria": "Cited answer",
            },
            "model": {
                "provider": "fake",
                "model": "fake-large",
                "account_id": "acct_secret",
            },
            "capabilities": {"tool_packs": ["research"], "skills": ["web-research"]},
            "policy": {"autonomy": "ask"},
            "remote_roles": {"bob": "view"},
        }
    )


def _manifest(payload: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return json.loads(archive.read("palimind-import.json"))


def _fresh_db(tmp_path: Path) -> None:
    import os

    os.environ["PALIMIND_STATE_DB"] = str(tmp_path / "fresh.db")
    state_store._initialised.clear()
    schema.reset_for_tests()


def test_round_trip_profile_triggers_and_memories(tmp_path) -> None:
    agent = _agent()
    trigger_service.create_trigger(
        agent.id,
        {
            "schedule": "every 15 minutes",
            "template": "Check the build.",
            "filter": {"auto_run": False},
        },
    )
    memory_service.create_memory(agent.id, {"content": "Prefers pytest", "type": "preference"})
    payload = agent_archive.export_agents([agent.id])
    manifest = agent_archive.validate_archive(payload)
    assert manifest["format"] == agent_archive.FORMAT
    assert manifest["version"] == 1
    exported = manifest["agents"][0]
    assert exported["profile"]["name"] == "archive-agent"
    assert exported["profile"]["charter"]["instructions"] == "Be exact."
    assert exported["triggers"][0]["schedule"] == "every 15 minutes"
    assert exported["memories"][0]["content"] == "Prefers pytest"

    _fresh_db(tmp_path)
    result = agent_archive.import_agents(payload)
    assert result["results"][0]["action"] == "created"
    restored = agent_service.get_agent(result["results"][0]["id"])
    assert restored.name == "archive-agent"
    assert restored.charter.instructions == "Be exact."
    assert restored.capabilities.tool_packs == ["research"]
    assert restored.model.account_id == ""
    assert restored.remote_roles == {}
    assert trigger_service.list_triggers(restored.id)[0]["schedule"] == "every 15 minutes"
    assert memory_service.list_memory(restored.id)[0]["content"] == "Prefers pytest"


def test_export_strips_secrets_and_local_access() -> None:
    agent = _agent("secret-agent")
    manifest = _manifest(agent_archive.export_agents([agent.id]))
    text = json.dumps(manifest)
    assert "acct_secret" not in text
    assert "remote_roles" not in text
    assert "password" not in text.lower()
    assert "account_id" not in manifest["agents"][0]["profile"].get("model", {})

    stripped = agent_archive._strip(
        {"api_key": "x", "nested": {"token": "y", "value": "keep"}, "name": "n"}
    )
    assert stripped == {"nested": {"value": "keep"}, "name": "n"}


def test_conflicts_skip_and_rename() -> None:
    agent = _agent("conflict")
    payload = agent_archive.export_agents([agent.id])
    skipped = agent_archive.import_agents(payload, conflict="skip")
    assert skipped["results"][0]["action"] == "skipped"
    assert len([item for item in agent_service.list_agents(include_archived=True) if item["name"] == "conflict"]) == 1

    renamed = agent_archive.import_agents(payload, conflict="rename")
    assert renamed["results"][0]["name"] == "conflict-copy"
    from palimind.agent_os.store import agents as agent_store

    assert agent_store.get_agent_by_name("conflict-copy") is not None


def test_invalid_archives_are_rejected() -> None:
    with pytest.raises(agent_archive.ArchiveError):
        agent_archive.validate_archive(b"not a zip")

    agent = _agent("bad-version")
    payload = agent_archive.export_agents([agent.id])
    manifest = _manifest(payload)
    manifest["version"] = 99
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("palimind-import.json", json.dumps(manifest))
    with pytest.raises(agent_archive.ArchiveError):
        agent_archive.validate_archive(out.getvalue())

    bad = io.BytesIO()
    with zipfile.ZipFile(bad, "w") as archive:
        archive.writestr("../escape.json", "{}")
    with pytest.raises(agent_archive.ArchiveError):
        agent_archive.validate_archive(bad.getvalue())


def test_template_round_trip_has_no_memories(tmp_path) -> None:
    agent = _agent("template")
    memory_service.create_memory(agent.id, {"content": "private memory"})
    payload = agent_archive.export_template(agent.id)
    manifest = agent_archive.validate_archive(payload, template=True)
    assert manifest["format"] == agent_archive.TEMPLATE_FORMAT
    assert manifest["agents"][0]["memories"] == []

    _fresh_db(tmp_path)
    result = agent_archive.import_agents(payload, template=True)
    restored = agent_service.get_agent(result["results"][0]["id"])
    assert restored.name == "template"
    assert memory_service.list_memory(restored.id) == []
