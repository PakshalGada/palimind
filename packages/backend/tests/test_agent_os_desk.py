"""Phase 6 contracts: desk state/actions and the teach record/replay loop."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import desk as desk_service
from palimind.agent_os.services import teach as teach_service
from palimind.agent_os.store import schema as schema_store
from palimind.agent_os.store import teach as teach_store
from palimind.agents.tools.base import ToolContext, ToolResult
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    yield
    schema_store.reset_for_tests()
    state_store._initialised.clear()


def _agent(name: str = "alpha"):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "instructions": "Be brief.",
            "model": {"provider": "fake", "model": "fake"},
            "capabilities": {"tool_packs": ["custom"], "tools": []},
        }
    )


class FakeStepTool:
    def __init__(self, output: str = "ok") -> None:
        self.output = output

    async def run(self, ctx: ToolContext, **kwargs):
        return ToolResult(ok=True, output=self.output)

    @property
    def name(self) -> str:
        return "browser_navigate"


def test_desk_view_actions_takeover_and_files(tmp_path: Path, monkeypatch) -> None:
    agent = _agent()
    workspace = Path(agent_service.ensure_workspace(agent))
    (workspace / "brief.md").write_text("hello")

    view = desk_service.view(agent)
    assert view["state"]["state"] == "idle"
    assert view["workspace"]["root"] == str(workspace)
    assert any(item["name"] == "brief.md" for item in view["open_files"])

    desk_service.record_action(
        agent.id,
        kind="browser",
        action="navigate",
        target="https://example.com",
        detail="Opened",
        args={"tool": "browser_navigate", "url": "https://example.com"},
    )
    actions = desk_service.actions(agent.id)
    assert actions[-1]["action"] == "navigate"

    state = desk_service.takeover(agent.id, reason="login")
    assert state["takeover"] == "user"
    state = desk_service.release(agent.id)
    assert state["takeover"] == "agent"

    monkeypatch.setattr(
        desk_service,
        "_capture_frame",
        lambda _agent: {"available": True, "image": "data:image/png;base64,AAAA"},
    )
    frame = desk_service.frame(agent)
    assert frame["available"] is True

    state = desk_service.stop(agent.id)
    assert state["state"] == "stopped"


def test_teach_records_redacts_dry_runs_and_saves(tmp_path: Path, monkeypatch) -> None:
    from palimind.agents import skills as skills_store

    monkeypatch.setattr(skills_store, "SKILLS_DIR", tmp_path / "skills")
    agent = _agent()
    session = teach_service.start_recording(agent.id, title="Check status")
    desk_service.record_action(
        agent.id,
        kind="browser",
        action="navigate",
        target="https://example.com",
        args={"tool": "browser_navigate", "url": "https://example.com"},
    )
    desk_service.record_action(
        agent.id,
        kind="browser",
        action="click",
        target="Sign in",
        args={"tool": "browser_click", "text": "Sign in"},
    )
    desk_service.record_action(
        agent.id,
        kind="desktop",
        action="type",
        target="Password",
        detail="typed",
        args={"tool": "desktop_act", "action": "type", "text": "hunter2", "field": "password"},
    )
    stopped = teach_service.stop_recording(session["id"])
    draft = stopped["draft"]
    assert stopped["status"] == "draft"
    assert len(draft["steps"]) == 3
    secret = next(step for step in draft["steps"] if step["sensitive"])
    assert secret["value"] == "***"
    assert secret["requires_input"] is True
    assert draft["variables"]
    assert draft["preconditions"]
    assert draft["steps"][-1]["verification"]

    dry = teach_service.dry_run(session["id"])
    assert len(dry["steps"]) == 3
    assert dry["ready"] is True
    assert dry["needs_approval"] is True

    saved = teach_service.save_skill(session["id"])
    assert saved["skill"]["id"].startswith("taught-")
    assert skills_store.get_skill(saved["skill"]["id"]) is not None
    assert teach_store.get_session(session["id"])["status"] == "saved"


def test_teach_replay_completes_and_pauses_on_policy_or_mismatch() -> None:
    agent = _agent()
    session = teach_service.start_recording(agent.id, title="Read page")
    desk_service.record_action(
        agent.id,
        kind="browser",
        action="navigate",
        target="https://example.com",
        args={"tool": "browser_navigate", "url": "https://example.com"},
    )
    teach_service.stop_recording(session["id"])

    async def driver(step, agent):
        return {"ok": True, "output": "https://example.com", "error": ""}

    completed = asyncio.run(teach_service.replay(session["id"], driver=driver))
    assert completed["status"] == "completed"

    async def mismatch(step, agent):
        return {"ok": True, "output": "https://other.example", "error": ""}

    paused = asyncio.run(teach_service.replay(session["id"], driver=mismatch))
    assert paused["status"] == "paused"
    assert paused["reason"]

    ask_session = teach_service.start_recording(agent.id, title="Click")
    desk_service.record_action(
        agent.id,
        kind="browser",
        action="click",
        target="Submit",
        args={"tool": "browser_click", "text": "Submit"},
    )
    teach_service.stop_recording(ask_session["id"])
    pending = asyncio.run(teach_service.replay(ask_session["id"], driver=driver))
    assert pending["status"] == "paused"
    assert pending["pending_step"] == 0
