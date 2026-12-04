"""In-turn subagent registry, delivery and policy limits."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from palimind.agent_os.domain.models import RunStatus
from palimind.agent_os.engine.loop import AgentEngine
from palimind.agent_os.engine.providers.fake import ScriptedProvider
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat, subagents
from palimind.agent_os.store import schema
from palimind.agent_os.store import subagents as subagent_store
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


def _agent(name: str, *, packs: list[str] | None = None, autonomy: str = "ask"):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": packs or ["custom"]},
            "policy": {"autonomy": autonomy},
        }
    )


def test_parent_receives_child_result_in_the_same_turn() -> None:
    parent = _agent("parent")
    child = _agent("child")
    provider = ScriptedProvider(
        [
            [
                ProviderEvent(
                    "tool_call",
                    {
                        "name": "spawn_subagent",
                        "arguments": {"agent": child.name, "brief": "Do the child task"},
                    },
                )
            ],
            [ProviderEvent("message", {"text": "child done"})],
            [ProviderEvent("message", {"text": "parent done"})],
        ]
    )
    engine = AgentEngine(provider_factory=lambda _pid: provider)
    result = asyncio.run(chat.send_and_wait(parent.id, "coordinate", engine=engine))
    assert result["run"].status is RunStatus.COMPLETED
    assert result["run"].output == "parent done"
    assert "child done" in provider.calls[-1][-1]["content"]

    links = subagent_store.list_for_run(result["run"].id)
    assert len(links) == 1
    assert links[0]["child_agent_id"] == child.id
    assert links[0]["status"] == "completed"
    assert links[0]["result"] == "child done"
    assert links[0]["depth"] == 1


def test_subagent_policy_rejects_wider_packs_and_depth() -> None:
    parent = _agent("policy-parent", packs=["research"])
    wide = _agent("wide-child", packs=["code"])
    with pytest.raises(subagents.SubagentError):
        subagents.check_policy(parent, wide, depth=1, parent_run_id="run-x")

    narrow = _agent("narrow-child", packs=["research"])
    subagents.check_policy(parent, narrow, depth=1, parent_run_id="run-y")
    with pytest.raises(subagents.SubagentError):
        subagents.check_policy(parent, narrow, depth=subagents.MAX_DEPTH, parent_run_id="run-y")


def test_subagent_fanout_limit() -> None:
    parent = _agent("fanout-parent")
    child = _agent("fanout-child")
    for index in range(subagents.MAX_CHILDREN):
        subagent_store.create(
            "run-fanout", parent.id, child.id, depth=1, brief=f"child {index}"
        )
    with pytest.raises(subagents.SubagentError):
        subagents.check_policy(parent, child, depth=1, parent_run_id="run-fanout")
