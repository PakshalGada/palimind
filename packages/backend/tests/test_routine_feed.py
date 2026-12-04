"""Routine calendar feed and run-source compatibility."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import routines as routine_service
from palimind.agent_os.services import triggers as trigger_service
from palimind.agent_os.store import schema
from palimind.agent_os.store import triggers as trigger_store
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


def _agent(name: str):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": ["custom"]},
        }
    )


def _routine(agent_id: str, *, paused: bool = False):
    routine = routine_service.create_routine(
        agent_id,
        {
            "schedule": "every 15 minutes",
            "template": "Check the build.",
            "filter": {"auto_run": False},
        },
    )
    if paused:
        routine_service.set_paused(routine["id"], True)
    return routine


def test_manual_script_and_webhook_runs_record_their_source() -> None:
    owner = _agent("source-owner")
    routine = _routine(owner.id)
    trigger = trigger_store.require_trigger(routine["id"])

    assert routine_service.run_now(routine["id"]) is not None
    trigger_service.fire(
        trigger,
        scheduled_for="2026-01-01T00:00:00+00:00",
        origin="manual",
        source="script",
        force=True,
    )
    webhook = routine_service.create_routine(
        owner.id,
        {
            "kind": "webhook",
            "template": "Webhook work.",
            "filter": {"auto_run": False},
        },
    )
    status, _ = trigger_service.handle_webhook(
        webhook["id"], b"{}", delivery_id="delivery-source"
    )
    assert status == 202

    manual_sources = {item["source"] for item in routine_service.run_history(routine["id"])}
    assert {"test", "script"} <= manual_sources
    webhook_sources = {
        item["source"] for item in routine_service.run_history(webhook["id"])
    }
    assert "webhook" in webhook_sources


def test_calendar_ics_lists_active_and_tentative_occurrences() -> None:
    owner = _agent("calendar-owner")
    active = _routine(owner.id)
    paused = _routine(owner.id, paused=True)

    ics = routine_service.calendar_ics(
        now=datetime(2026, 1, 5, 9, 0, tzinfo=UTC), days=1
    )
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert "X-WR-CALNAME:PaliMind routines" in ics
    assert "SUMMARY:Check the build." in ics
    assert "STATUS:CONFIRMED" in ics
    assert "STATUS:TENTATIVE" in ics
    assert f"UID:{active['id']}-" in ics
    assert f"UID:{paused['id']}-" in ics
    assert "DTSTART:20260105T091500Z" in ics
    assert ics.rstrip().endswith("END:VCALENDAR")


def test_feed_token_lifecycle_and_private_calendar(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "feed-agent",
                "display_name": "Feed",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        client.post(
            f"/api/v2/agents/{agent['id']}/routines",
            json={
                "schedule": "every 15 minutes",
                "template": "Feed routine.",
                "filter": {"auto_run": False},
            },
        )

        assert client.get("/api/v2/routines/feed").json()["url"] is None
        # A guessed token must not turn the feed on as a side effect.
        assert client.get("/routines/calendar.ics?token=guess").status_code == 404
        assert routine_service.feed_url() is None

        created = client.post("/api/v2/routines/feed").json()
        assert created["url"]
        token = parse_qs(urlparse(created["url"]).query)["token"][0]

        feed = client.get(f"/routines/calendar.ics?token={token}")
        assert feed.status_code == 200
        assert feed.headers["content-type"].startswith("text/calendar")
        assert "SUMMARY:Feed routine." in feed.text

        assert client.get("/routines/calendar.ics?token=wrong").status_code == 404

        rotated = client.post("/api/v2/routines/feed?rotate=true").json()
        rotated_token = parse_qs(urlparse(rotated["url"]).query)["token"][0]
        assert rotated_token != token
        assert client.get(f"/routines/calendar.ics?token={token}").status_code == 404

        removed = client.delete("/api/v2/routines/feed").json()
        assert removed["url"] is None
        assert removed["removed"] is True
        assert (
            client.get(f"/routines/calendar.ics?token={rotated_token}").status_code
            == 404
        )


def test_automation_api_runs_record_script_source(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as client:
        agent = client.post(
            "/api/v2/agents",
            json={
                "name": "script-agent",
                "display_name": "Script",
                "model": {"provider": "fake", "model": "fake-large"},
                "capabilities": {"tool_packs": ["custom"]},
            },
        ).json()["agent"]
        routine = client.post(
            f"/api/v2/agents/{agent['id']}/routines",
            json={
                "schedule": "every 15 minutes",
                "template": "Script routine.",
                "filter": {"auto_run": False},
            },
        ).json()["routine"]
        run = client.post(f"/api/automation/v2/routines/{routine['id']}/run")
        assert run.status_code == 202
        history = client.get(f"/api/v2/routines/{routine['id']}/runs").json()["runs"]
        assert history[0]["source"] == "script"
