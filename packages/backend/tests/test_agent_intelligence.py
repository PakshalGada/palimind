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


def test_runtime_error_fails_over_only_before_work() -> None:
    from palimind.agent_os.engine.provider import ProviderError

    class FailingProvider:
        id = "broken"
        capabilities = ProviderCapabilities(tools=True, streaming=True)

        async def list_models(self):
            return []

        async def start_session(self, thread_id: str, **_: Any) -> str:
            return thread_id

        async def resume_session(self, thread_id: str, session_id: str, **_: Any) -> str:
            return session_id or thread_id

        async def send_turn(self, *args: Any, **kwargs: Any):
            raise ProviderError("provider crashed")
            yield  # pragma: no cover

        async def close(self) -> None:
            return None

    agent = agent_service.create_agent(
        {
            "name": f"failover-{_SEQ + 1}",
            "display_name": "Failover",
            "model": {
                "provider": "broken",
                "model": "broken-model",
                "fallback": [{"provider": "fake", "model": "fake-large"}],
            },
            "capabilities": {"tool_packs": ["custom"]},
        }
    )
    provider = ScriptedProvider([[ProviderEvent("message", {"text": "recovered"})]])
    broken = FailingProvider()

    def factory(pid: str):
        return broken if pid == "broken" else (provider if pid == "fake" else None)

    engine = AgentEngine(provider_factory=factory)
    result = asyncio.run(chat.send_and_wait(agent.id, "hi", engine=engine))
    assert result["run"].status is RunStatus.COMPLETED
    assert result["run"].output == "recovered"
    assert result["run"].model == "fake-large"


def test_side_question_is_ephemeral() -> None:
    from palimind.agent_os.services import side_questions
    from palimind.agent_os.store import threads as v2_threads

    agent = _agent()
    thread = v2_threads.ensure_thread(agent.id)
    before = v2_threads.count_messages(thread.id)
    provider = ScriptedProvider([[ProviderEvent("message", {"text": "It is ready."})]])
    result = asyncio.run(
        side_questions.ask(
            agent.id,
            "Is the release ready?",
            provider_factory=lambda _pid: provider,
        )
    )
    assert result["answer"] == "It is ready."
    assert v2_threads.count_messages(thread.id) == before


def test_hidden_agents_leave_the_roster_and_refuse_work() -> None:
    from palimind.agent_os.services import chat as chat_service
    from palimind.agent_os.store import agents as v2_agents

    agent = _agent()
    hidden = agent_service.hide_agent(agent.id)
    assert hidden.hidden_at
    assert agent.id not in {item.id for item in v2_agents.list_agents()}
    assert agent.id in {item["id"] for item in agent_service.list_hidden()}
    try:
        chat_service.send_message(agent.id, "hello")
    except Exception as exc:
        assert "hidden" in str(exc).lower()
    else:  # pragma: no cover - the guard must fire
        raise AssertionError("hidden agent accepted work")
    agent_service.unhide_agent(agent.id)
    assert agent.id in {item.id for item in v2_agents.list_agents()}


def test_sections_group_and_unassign_agents() -> None:
    from palimind.agent_os.services import sections as section_service

    agent = _agent()
    section = section_service.create_section("Research")
    assigned = section_service.assign_agent(agent.id, section["id"])
    assert assigned["section_id"] == section["id"]
    assert section_service.list_sections()[0]["name"] == "Research"
    section_service.delete_section(section["id"])
    from palimind.agent_os.store import agents as v2_agents

    assert v2_agents.get_agent(agent.id).section_id == ""


def test_agent_can_create_and_update_a_restricted_teammate() -> None:
    from palimind.agent_os.store import agents as v2_agents

    caller = _agent(packs=["research"])
    provider = ScriptedProvider(
        [
            [
                ProviderEvent(
                    "tool_call",
                    {
                        "name": "agent_create",
                        "arguments": {
                            "name": "helper",
                            "display_name": "Helper",
                            "role": "Writer",
                            "tool_packs": ["research", "code"],
                            "autonomy": "act",
                        },
                    },
                )
            ],
            [
                ProviderEvent(
                    "tool_call",
                    {
                        "name": "agent_update",
                        "arguments": {
                            "agent_id": "ag_missing",
                            "instructions": "Be brief.",
                        },
                    },
                )
            ],
            [ProviderEvent("message", {"text": "done"})],
        ]
    )
    engine = AgentEngine(provider_factory=lambda _pid: provider)
    result = asyncio.run(chat.send_and_wait(caller.id, "make a helper", engine=engine))
    assert result["run"].status is RunStatus.COMPLETED
    helper = v2_agents.get_agent_by_name("helper")
    assert helper is not None
    assert helper.capabilities.tool_packs == ["research"]
    assert helper.policy.autonomy == "ask"

    # The update of a missing agent is a model-readable error, not a crash.
    assert "not found" in provider.calls[2][-1]["content"].lower()


def test_agent_can_create_and_list_routines() -> None:
    from palimind.agent_os.services import triggers as trigger_service

    agent = _agent()
    provider = ScriptedProvider(
        [
            [
                ProviderEvent(
                    "tool_call",
                    {
                        "name": "routine_create",
                        "arguments": {
                            "schedule": "every 15 minutes",
                            "instructions": "Check the build and report failures.",
                        },
                    },
                )
            ],
            [ProviderEvent("message", {"text": "routine created"})],
        ]
    )
    engine = AgentEngine(provider_factory=lambda _pid: provider)
    result = asyncio.run(chat.send_and_wait(agent.id, "check the build hourly", engine=engine))
    assert result["run"].status is RunStatus.COMPLETED
    routines = trigger_service.list_triggers(agent.id)
    assert len(routines) == 1
    assert routines[0]["schedule"] == "every 15 minutes"
    assert "Check the build" in routines[0]["template"]


def test_agent_can_open_and_list_a_wait() -> None:
    from palimind.agent_os.services import waits as wait_service

    agent = _agent()
    provider = ScriptedProvider(
        [
            [
                ProviderEvent(
                    "tool_call",
                    {
                        "name": "await_event",
                        "arguments": {"note": "Wait for the deploy"},
                    },
                )
            ],
            [ProviderEvent("message", {"text": "waiting"})],
        ]
    )
    engine = AgentEngine(provider_factory=lambda _pid: provider)
    result = asyncio.run(chat.send_and_wait(agent.id, "deploy then check", engine=engine))
    assert result["run"].status is RunStatus.COMPLETED
    waits = wait_service.list_waits(agent.id, status="open")
    assert len(waits) == 1
    assert waits[0]["note"] == "Wait for the deploy"


def test_attachments_reach_the_model_as_paths() -> None:
    agent = _agent()
    provider = ScriptedProvider([[ProviderEvent("message", {"text": "read it"})]])
    engine = AgentEngine(provider_factory=lambda _pid: provider)
    result = asyncio.run(
        chat.send_and_wait(
            agent.id,
            "summarize this",
            engine=engine,
            attachments=[
                {"name": "brief.pdf", "path": "/tmp/brief.pdf", "kind": "pdf", "size": 1234}
            ],
        )
    )
    assert result["run"].status is RunStatus.COMPLETED
    sent = provider.calls[0][-1]["content"]
    assert "Attachments:" in sent
    assert "brief.pdf" in sent
    assert "/tmp/brief.pdf" in sent


def test_html_render_becomes_a_visual_attachment_on_the_answer() -> None:
    agent = agent_service.create_agent(
        {
            "name": f"visual-{_SEQ + 1}",
            "display_name": "Visual",
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": ["custom"]},
            "policy": {"autonomy": "act"},
        }
    )
    provider = ScriptedProvider(
        [
            [
                ProviderEvent(
                    "tool_call",
                    {
                        "name": "html_render",
                        "arguments": {
                            "html": "<h1>Release</h1><p>All green.</p>",
                            "title": "Release board",
                            "height": 320,
                        },
                    },
                )
            ],
            [ProviderEvent("message", {"text": "Here is the board."})],
        ]
    )
    engine = AgentEngine(
        provider_factory=lambda _pid: provider,
        tool_executor=ToolExecutor(),
    )
    result = asyncio.run(chat.send_and_wait(agent.id, "show the release board", engine=engine))
    assert result["run"].status is RunStatus.COMPLETED
    answer = result["messages"][-1]
    assert answer.content == "Here is the board."
    visuals = [item for item in answer.attachments if item.get("kind") == "visual"]
    assert len(visuals) == 1
    assert visuals[0]["title"] == "Release board"
    assert visuals[0]["height"] == 320
    assert visuals[0]["url"].startswith("/api/visuals/")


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
