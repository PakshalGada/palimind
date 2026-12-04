"""Contracts for the shared agent intelligence layer.

Covers the legacy-to-typed tool bridge, prompt conduct, progressive skills,
essential memory, tool discovery and v2 context compaction.  No model is
started; every provider is scripted.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain.models import RunStatus
from palimind.agent_os.engine.loop import AgentEngine, compact_messages, system_prompt
from palimind.agent_os.engine.providers.fake import ScriptedProvider
from palimind.agent_os.engine.tools import (
    ToolExecutor,
    allowed_tool_names,
    describe_tools,
    search_tools,
    tool_schemas,
)
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat
from palimind.agent_os.store import schema as schema_store
from palimind.agents import memory, skills
from palimind.agents.catalog import TOOL_PACKS
from palimind.agents.conduct import AGENT_CONDUCT
from palimind.agents.providers.base import ProviderCapabilities, ProviderEvent
from palimind.agents.tools import get_registry
from palimind.agents.tools.base import Tool, ToolContext, ToolResult
from palimind.storage import state_store

_SEQ = 0


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_REVIEW_TIMEOUT", "5")
    monkeypatch.setattr(skills, "SKILLS_DIR", tmp_path / "skills")
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    chat.reset_for_tests()
    yield
    chat.reset_for_tests()
    schema_store.reset_for_tests()
    state_store._initialised.clear()


def _agent(
    *,
    tools: list[str] | None = None,
    packs: list[str] | None = None,
    skills_: list[str] | None = None,
):
    global _SEQ
    _SEQ += 1
    payload: dict[str, Any] = {
        "name": f"alpha-{_SEQ}",
        "display_name": "Alpha",
        "instructions": "Be brief.",
        "model": {"provider": "fake", "model": "fake-large"},
        "capabilities": {
            "tool_packs": packs if packs is not None else (["custom"] if tools else []),
            "tools": tools or [],
            "skills": skills_ or [],
        },
    }
    return agent_service.create_agent(payload)


class EchoTool(Tool):
    name = "echo"
    description = "Echo text"
    permissions = ("fs-read",)
    timeout_s = 5

    async def run(self, ctx: ToolContext, text: str = "") -> ToolResult:
        return ToolResult(ok=True, output=f"echo:{text}")


def test_tool_bridge_merges_legacy_tools_and_packs_resolve() -> None:
    registry = get_registry()
    # Typed manifests still exist and legacy capabilities are reachable.
    assert "web-search" in registry
    assert "web_search" in registry
    assert "browser_open" in registry
    assert len(registry) > 100

    for pack, names in TOOL_PACKS.items():
        missing = [name for name in names if name not in registry]
        assert not missing, f"{pack} references unregistered tools: {missing}"


def test_v2_packs_expose_real_tools() -> None:
    agent = _agent(packs=["research"])
    names = allowed_tool_names(agent)
    assert len(names) >= 10
    assert "browser_open" in names
    assert "web_search" in names

    agent = _agent(packs=["desktop"])
    assert "desktop_snapshot" in allowed_tool_names(agent)


def test_conduct_and_skill_index_are_in_prompt() -> None:
    skill_dir = skills.SKILLS_DIR / "release-check"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: Release check\ndescription: Verify a release.\n---\n"
        "Run the full test suite and inspect the diff.\n",
        encoding="utf-8",
    )
    agent = _agent(skills_=["release-check"])
    prompt = system_prompt(agent, user_text="check the release")
    assert "How to answer" in prompt
    assert AGENT_CONDUCT.splitlines()[0] in prompt
    assert "- release-check: Release check" in prompt
    # The body is loaded on demand, not injected into every prompt.
    assert "Run the full test suite" not in prompt


def test_essential_memory_is_separate_from_searchable(tmp_path, monkeypatch) -> None:
    store = tmp_path / "memory.json"
    monkeypatch.setattr(memory, "_memory_path", lambda _agent_id: store)
    memory.append_memory(
        "agent-x", "preference", "Always answer in British English.", essential=True
    )
    memory.append_memory("agent-x", "fact", "The project uses SQLite.")
    essential = memory.essential_memories("agent-x")
    assert [entry["content"] for entry in essential] == ["Always answer in British English."]


def test_v2_agent_memory_roundtrip() -> None:
    agent = _agent()
    memory.append_memory(agent.id, "preference", "Prefers pytest over unittest.", essential=True)
    prompt = system_prompt(agent, user_text="how should I test this?")
    assert "[ESSENTIAL MEMORY]" in prompt
    assert "Prefers pytest over unittest." in prompt


def test_tool_discovery_and_describe() -> None:
    agent = _agent(packs=["web"])
    results = search_tools(agent, "open a website", 5)
    assert results
    assert all(item["name"] in allowed_tool_names(agent) for item in results)
    described = describe_tools(agent, ["browser_open"])
    assert described["tools"][0]["name"] == "browser_open"
    assert "parameters" in described["tools"][0]


def test_v2_virtual_tools_are_exposed() -> None:
    agent = _agent(packs=["research"])
    names = {item["function"]["name"] for item in tool_schemas(agent)}
    assert {"tool_search", "tool_describe", "tool_call", "read_skill", "ask_user"} <= names


def test_v2_tool_call_reaches_an_unlisted_tool() -> None:
    agent = _agent(packs=["custom"], tools=["ask_user"])
    provider = ScriptedProvider(
        [
            [
                ProviderEvent(
                    "tool_call",
                    {
                        "name": "tool_call",
                        "arguments": {"name": "echo", "arguments": {"text": "hi"}},
                    },
                )
            ],
            [ProviderEvent("message", {"text": "done"})],
        ]
    )
    engine = AgentEngine(
        provider_factory=lambda _pid: provider,
        tool_executor=ToolExecutor(registry={"echo": EchoTool()}),
    )
    result = asyncio.run(chat.send_and_wait(agent.id, "use echo", engine=engine))
    assert result["run"].status is RunStatus.COMPLETED
    assert any(item["type"] == ev.RUN_TOOL for item in result["run"].trace)
    assert provider.calls[1][-1]["content"].startswith("Tool 'echo' returned:")


def test_v2_agents_can_be_seen_and_delegated_to(tmp_path) -> None:
    from palimind.agents import task_tools
    from palimind.llm.mixture_of_expert.tools import set_tool_context

    caller = _agent()
    target = _agent()
    set_tool_context(tmp_path, agent_id=caller.id, run_id="run-1", write_access=True)
    listed = task_tools.list_agents()
    assert target.label in listed
    delegated = task_tools.send_message(target.name, "Summarize the release notes.")
    assert '"delegated": true' in delegated
    assert target.id in delegated


def test_delegated_v2_result_is_relayed_to_the_caller(tmp_path) -> None:
    import time

    from palimind.agent_os.domain.models import TaskStatus
    from palimind.agent_os.services import work as work_service
    from palimind.agent_os.store import threads as v2_threads
    from palimind.agent_os.store import work as work_store
    from palimind.agents import task_tools
    from palimind.llm.mixture_of_expert.tools import set_tool_context

    caller = _agent()
    target = _agent()
    thread = v2_threads.ensure_thread(caller.id)
    set_tool_context(tmp_path, agent_id=caller.id, session_id=thread.id, write_access=True)
    task = work_service.create_task(target.id, {"title": "Check", "brief": "Do the thing"})
    record = work_store.require_task(task["id"])
    record.status = TaskStatus.COMPLETED
    work_store.update_task(record)

    task_tools._watch_v2_task(caller.id, thread.id, target.label, task["id"])
    deadline = time.time() + 3
    messages = []
    while time.time() < deadline and not messages:
        messages = v2_threads.list_messages(thread.id)
        time.sleep(0.05)
    assert messages
    assert "Teammate" in messages[-1].content
    assert "completed" in messages[-1].content


def test_backup_provider_takes_over_when_primary_is_unavailable() -> None:
    class BrokenProvider:
        id = "broken"
        capabilities = ProviderCapabilities(tools=True, streaming=True)

        async def list_models(self):
            raise RuntimeError("provider is not running")

    agent = agent_service.create_agent(
        {
            "name": f"fallback-{_SEQ + 1}",
            "display_name": "Fallback",
            "model": {
                "provider": "broken",
                "model": "missing",
                "fallback": [{"provider": "fake", "model": "fake-large"}],
            },
            "capabilities": {"tool_packs": ["custom"]},
        }
    )
    provider = ScriptedProvider([[ProviderEvent("message", {"text": "from backup"})]])
    broken = BrokenProvider()

    def factory(pid: str):
        return broken if pid == "broken" else (provider if pid == "fake" else None)

    engine = AgentEngine(provider_factory=factory)
    result = asyncio.run(chat.send_and_wait(agent.id, "hi", engine=engine))
    assert result["run"].status is RunStatus.COMPLETED
    assert result["run"].output == "from backup"
    assert result["run"].model == "fake-large"


def test_compact_messages_keeps_system_and_newest() -> None:
    messages = [{"role": "system", "content": "system"}] + [
        {
            "role": "user" if index % 2 == 0 else "assistant",
            "content": f"message-{index} " + ("x" * 60),
        }
        for index in range(40)
    ]
    compacted = compact_messages(messages, max_chars=500, keep_last=6)
    assert compacted[0]["role"] == "system"
    assert compacted[-1]["content"].startswith("message-39")
    assert any("[Earlier conversation condensed" in str(item["content"]) for item in compacted)
    assert len(compacted) < len(messages)
