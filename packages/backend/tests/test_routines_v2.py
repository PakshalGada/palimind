"""v2 routines, run history, flows, webhook receipts and automation API."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from pathlib import Path

import pytest

from palimind.agent_os.engine.loop import AgentEngine
from palimind.agent_os.engine.providers.fake import ScriptedProvider
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import routines as routine_service
from palimind.agent_os.services import work
from palimind.agent_os.store import routines as routine_store
from palimind.agent_os.store import schema
from palimind.agents.providers.base import ProviderEvent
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


def _agent(name: str, packs: list[str] | None = None):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": packs or ["custom"]},
        }
    )


def _engine(text: str = "routine answer") -> AgentEngine:
    provider = ScriptedProvider([[ProviderEvent("message", {"text": text})]])
    return AgentEngine(provider_factory=lambda _pid: provider)


def test_routine_create_pause_resume_history_and_flow() -> None:
    owner = _agent("routine-owner")
    target = _agent("routine-target")
    routine = routine_service.create_routine(
        owner.id,
        {
            "schedule": "every 15 minutes",
            "template": "Check the build.",
            "filter": {"auto_run": False},
        },
    )
    assert routine["filter"]["routine"] is True
    assert routine_service.list_routines(owner.id)[0]["id"] == routine["id"]
    assert routine_service.set_paused(routine["id"], True)["enabled"] is False
    assert routine_service.set_paused(routine["id"], False)["enabled"] is True

    link = routine_service.add_flow(routine["id"], target.id)
    assert link["target_agent_id"] == target.id

    task = routine_service.run_now(routine["id"])
    assert task is not None
    asyncio.run(work.run_task_and_wait(task["id"], engine=_engine("build green")))
    history = routine_service.run_history(routine["id"])
    assert history
    assert history[0]["task_status"] in ("completed", "review")
    assert history[0]["answer"] == "build green"

    target_tasks = work.list_tasks(agent_id=target.id)["tasks"]
    assert target_tasks
    assert target_tasks[0]["metadata"]["flow_from"] == task["id"]
    assert "build green" in target_tasks[0]["brief"]


def test_webhook_signature_receipt_and_duplicate() -> None:
    owner = _agent("webhook-owner")
    routine = routine_service.create_routine(
        owner.id,
        {
            "kind": "webhook",
            "template": "Handle event",
            "filter": {"secret": "whsec_test", "auto_run": False},
        },
    )
    body = json.dumps({"event": "build", "ok": True}).encode()
    signature = hmac.new(b"whsec_test", body, hashlib.sha256).hexdigest()
    from palimind.agent_os.services import triggers as trigger_service

    status, payload = trigger_service.handle_webhook(
        routine["id"], body, signature=f"sha256={signature}", delivery_id="delivery-1"
    )
    assert status == 202
    assert payload["receipt_id"] == "delivery-1"
    receipt = routine_store.get_webhook_receipt(routine["id"], "delivery-1")
    assert receipt and receipt["status"] == "fired"

    duplicate_status, duplicate = trigger_service.handle_webhook(
        routine["id"], body, signature=f"sha256={signature}", delivery_id="delivery-1"
    )
    assert duplicate_status == 200
    assert duplicate["status"] == "duplicate"

    bad_status, _ = trigger_service.handle_webhook(
        routine["id"], body, signature="sha256=bad", delivery_id="delivery-2"
    )
    assert bad_status == 401


def test_routine_and_automation_api(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "api-home"))
    state_store._initialised.clear()
    schema.reset_for_tests()
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "api-routine",
                "display_name": "API",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        created = client.post(
            f"/api/v2/agents/{agent['id']}/routines",
            json={
                "schedule": "every 15 minutes",
                "template": "Ping",
                "filter": {"auto_run": False},
            },
        )
        assert created.status_code == 201
        routine = created.json()["routine"]
        assert client.get(f"/api/v2/agents/{agent['id']}/routines").json()["routines"]
        assert client.post(f"/api/v2/routines/{routine['id']}/pause").status_code == 200
        assert client.post(f"/api/v2/routines/{routine['id']}/resume").status_code == 200
        assert client.post(f"/api/v2/routines/{routine['id']}/run").status_code == 202
        assert client.get(f"/api/v2/routines/{routine['id']}/runs").json()["runs"]

        target = client.post(
            "/api/v2/agents",
            json={
                "name": "api-flow-target",
                "display_name": "Target",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        flow = client.post(
            f"/api/v2/routines/{routine['id']}/flows",
            json={"target_agent_id": target["id"]},
        )
        assert flow.status_code == 201
        assert client.get(f"/api/v2/routines/{routine['id']}/flows").json()["flows"]

        auto_agents = client.get("/api/automation/v2/agents").json()["agents"]
        assert auto_agents
        sent = client.post(
            f"/api/automation/v2/agents/{agent['id']}/messages",
            json={"text": "from automation", "client_message_id": "auto-1"},
        )
        assert sent.status_code == 202
        delivery_id = sent.json()["delivery"]["id"]
        assert client.get(f"/api/automation/v2/deliveries/{delivery_id}").status_code == 200
