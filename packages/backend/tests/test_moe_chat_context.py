"""MoE chat regressions: history, attachments, streaming and adaptive plans."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from palimind.llm import stream as llm_stream
from palimind.llm.mixture_of_expert import orchestrator
from palimind.llm.mixture_of_expert.planner import build_planner_prompt, build_synthesis_prompt


def _sse_events(chunks: list[str]) -> list[dict]:
    events = []
    for chunk in chunks:
        for line in chunk.splitlines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:]))
    return events


# ── conversation continuity ───────────────────────────────────────────────


def test_format_chat_history_strips_saved_process_block() -> None:
    history = [
        {"role": "user", "content": "Compare Postgres and SQLite"},
        {
            "role": "assistant",
            "content": (
                "Postgres is better for concurrent writes.\n\n"
                '<details class="moe-process-details">\n'
                "<summary>View Agent Process</summary>\n"
                "secret internal tool log\n"
                "</details>\n"
            ),
        },
        {"role": "user", "content": "What about the second one?"},
    ]

    text = orchestrator.format_chat_history(history)

    assert "Compare Postgres and SQLite" in text
    assert "Postgres is better" in text
    assert "secret internal tool log" not in text
    assert text.index("Compare Postgres") < text.index("What about the second one?")


def test_looks_like_followup_detects_pronoun_and_short_messages() -> None:
    assert orchestrator._looks_like_followup("What about the second one?") is True
    assert orchestrator._looks_like_followup("Why?") is True
    assert orchestrator._looks_like_followup("And the cost?") is True
    assert orchestrator._looks_like_followup("What is MoE?") is False
    assert orchestrator._looks_like_followup("hello") is False
    assert (
        orchestrator._looks_like_followup(
            "Compare PostgreSQL and SQLite for a small production application"
        )
        is False
    )


def test_rewrite_followup_query_uses_history(monkeypatch) -> None:
    prompts: list[str] = []

    def fake_chat(messages, model, url, **kwargs):
        prompts.append(messages[0]["content"])
        return {"content": "What are the drawbacks of SQLite?", "tool_calls": [], "usage": {}}

    monkeypatch.setattr(orchestrator, "llm_chat_safe", fake_chat)

    rewritten = orchestrator.rewrite_followup_query(
        "What about the second one?",
        "User: Compare Postgres and SQLite\nAssistant: ...",
        "light",
        "http://x",
    )

    assert rewritten == "What are the drawbacks of SQLite?"
    assert "What about the second one?" in prompts[0]
    assert "Compare Postgres and SQLite" in prompts[0]


# ── prompts ───────────────────────────────────────────────────────────────


def test_planner_prompt_is_adaptive_and_forbids_reviewer() -> None:
    prompt = build_planner_prompt("Compare two options", 4)
    assert "1 to 4" in prompt
    assert "Use ONE expert" in prompt
    assert "Do not create a" in prompt and "reviewer" in prompt


def test_synthesis_prompt_caps_long_outputs_and_marks_failures() -> None:
    prompt = build_synthesis_prompt(
        "Summarize",
        [
            {"agent_id": 1, "output": "x" * 50_000},
            {"agent_id": 2, "output": "[Agent 2 error: boom]"},
        ],
    )
    assert "characters of expert output elided" in prompt
    assert "did not produce a usable answer" in prompt
    assert "boom" not in prompt
    assert len(prompt) < 25_000


# ── pipeline context wiring ───────────────────────────────────────────────


def _route(**overrides):
    route = {
        "simple": False,
        "needs_web": False,
        "needs_docs": False,
        "needs_code": False,
        "needs_memory": False,
    }
    route.update(overrides)
    return route


def test_pipeline_injects_history_and_attachments(monkeypatch) -> None:
    prompts: dict[str, str] = {}
    agent_calls: list[dict] = []

    monkeypatch.setattr(orchestrator, "_is_trivial_query", lambda _q: False)
    monkeypatch.setattr(orchestrator, "route_query", lambda *_a, **_k: _route())
    monkeypatch.setattr(orchestrator, "MOE_VERIFY", False)
    monkeypatch.setattr(orchestrator, "MOE_MAX_CONCURRENCY", 1)

    plan = json.dumps(
        [
            {"agent_id": 1, "label": "Analyst", "task": "first aspect", "tools": []},
            {"agent_id": 2, "label": "Critic", "task": "second aspect", "tools": []},
        ]
    )

    def fake_chat(messages, model, url, *, error_prefix="[LLM error", **kwargs):
        prompts[error_prefix] = messages[0]["content"]
        if error_prefix == "[orchestrator error":
            return {"content": plan, "tool_calls": [], "usage": {}}
        return {"content": "synthesized answer", "tool_calls": [], "usage": {}}

    def fake_run_agent(agent_id, *args, **kwargs):
        agent_calls.append(kwargs)
        return f"output {agent_id}"

    monkeypatch.setattr(orchestrator, "llm_chat_safe", fake_chat)
    monkeypatch.setattr(orchestrator, "run_agent", fake_run_agent)

    result = asyncio.run(
        orchestrator.run_moe_pipeline(
            "compare the attached options in detail",
            "http://x",
            "orch",
            "worker",
            num_workers=2,
            short_term=[
                {"role": "user", "content": "Here are the two options"},
                {"role": "assistant", "content": "Option A is faster."},
            ],
            attachment_context="[ATTACHMENTS]\nSecret attachment data",
        )
    )

    assert result["synthesis"] == "synthesized answer"
    assert "Recent Conversation" in prompts["[orchestrator error"]
    assert "Secret attachment data" in prompts["[orchestrator error"]
    assert len(agent_calls) == 2
    for call in agent_calls:
        assert "Here are the two options" in call["history_context"]
        assert "Secret attachment data" in call["attachment_context"]
    assert "Recent Conversation" in prompts["[synthesis error"]
    assert "Secret attachment data" in prompts["[synthesis error"]


def test_single_expert_plan_skips_redundant_synthesis(monkeypatch) -> None:
    synthesis_calls = {"n": 0}

    monkeypatch.setattr(orchestrator, "_is_trivial_query", lambda _q: False)
    monkeypatch.setattr(orchestrator, "route_query", lambda *_a, **_k: _route())
    monkeypatch.setattr(orchestrator, "MOE_VERIFY", False)
    monkeypatch.setattr(orchestrator, "MOE_MAX_CONCURRENCY", 1)
    monkeypatch.setattr(orchestrator, "run_agent", lambda *_a, **_k: "solo answer")

    def fake_chat(messages, model, url, *, error_prefix="[LLM error", **kwargs):
        if error_prefix == "[synthesis error":
            synthesis_calls["n"] += 1
        return {
            "content": json.dumps(
                [{"agent_id": 1, "label": "Solo", "task": "answer it", "tools": []}]
            ),
            "tool_calls": [],
            "usage": {},
        }

    monkeypatch.setattr(orchestrator, "llm_chat_safe", fake_chat)

    result = asyncio.run(
        orchestrator.run_moe_pipeline(
            "give me a focused answer to this question",
            "http://x",
            "orch",
            "worker",
            num_workers=4,
        )
    )

    assert synthesis_calls["n"] == 0
    assert result["synthesis"] == "solo answer"


def test_ensure_plan_capability_merges_instead_of_dropping_an_expert() -> None:
    plan = [
        {"agent_id": 1, "label": "A", "task": "a", "tools": ["web_search"]},
        {"agent_id": 2, "label": "B", "task": "b", "tools": []},
    ]
    updated = orchestrator._ensure_plan_capability(
        plan, 2, ["run_python"], "Engineer", "write code", "q"
    )

    assert len(updated) == 2
    assert "run_python" in updated[-1]["tools"]
    assert "write code" in updated[-1]["task"]


def test_stream_completion_forwards_tokens(monkeypatch) -> None:
    def fake_stream(messages, model, url, **kwargs):
        yield {"type": "token", "text": "Hello "}
        yield {"type": "token", "text": "world"}
        yield {"type": "usage", "usage": {"prompt_tokens": 3, "completion_tokens": 2}}
        yield {"type": "done"}

    monkeypatch.setattr(orchestrator, "llm_chat_stream", fake_stream)
    events: list[dict] = []

    async def emit(event):
        events.append(event)

    content, usage, streamed, error = asyncio.run(
        orchestrator._stream_completion("prompt", "model", "http://x", emit)
    )

    assert content == "Hello world"
    assert usage == {"prompt_tokens": 3, "completion_tokens": 2}
    assert streamed is True
    assert error == ""
    assert [event["text"] for event in events] == ["Hello ", "world"]


# ── SSE mapping / chat stream ─────────────────────────────────────────────


def test_progress_event_mapping_for_new_moe_events() -> None:
    token = json.loads(
        llm_stream._progress_event_to_sse({"type": "synthesis_token", "text": "hi"})[0][
            len("data: ") :
        ]
    )
    assert token == {"type": "token", "text": "hi"}

    expert = json.loads(
        llm_stream._progress_event_to_sse({"type": "agent:token", "agent_id": 2, "text": "draft"})[
            0
        ][len("data: ") :]
    )
    assert expert == {"type": "agent:output_delta", "agent_id": 2, "text": "draft"}

    usage = json.loads(
        llm_stream._progress_event_to_sse(
            {"type": "moe_usage", "prompt_tokens": 10, "completion_tokens": 4}
        )[0][len("data: ") :]
    )
    assert usage == {"type": "agent:usage", "prompt_tokens": 10, "completion_tokens": 4}


def test_moe_stream_forwards_synthesis_tokens_and_final_text(monkeypatch) -> None:
    import palimind.llm.mixture_of_expert as moe_pkg

    async def fake_pipeline(**kwargs):
        await kwargs["on_progress"]({"type": "synthesis_token", "text": "partial "})
        await kwargs["on_progress"]({"type": "synthesis_token", "text": "draft"})
        return {
            "plan": [],
            "outputs": [],
            "synthesis": "partial final",
            "synthesis_streamed": True,
            "citations": None,
            "usage": {},
            "timings": {},
        }

    monkeypatch.setattr(moe_pkg, "run_moe_pipeline", fake_pipeline)

    async def main():
        response = await llm_stream.moe_mode_stream(
            "q", None, None, None, None, "http://x", "m", Path("/nonexistent"), "off"
        )
        return [chunk async for chunk in response.body_iterator]

    events = _sse_events(asyncio.run(main()))
    streamed = "".join(event.get("text", "") for event in events if event.get("type") == "token")
    assert "partial draft" in streamed
    assert any(
        event.get("type") == "answer_final" and event.get("text") == "partial final"
        for event in events
    )


def test_moe_stream_describes_images_for_text_experts(monkeypatch) -> None:
    import palimind.llm.mixture_of_expert as moe_pkg

    captured: dict = {}

    def fake_description(**kwargs):
        captured["images"] = kwargs.get("image_paths")
        yield "A chart showing quarterly revenue."

    async def fake_pipeline(**kwargs):
        captured["attachment_context"] = kwargs["attachment_context"]
        return {
            "plan": [],
            "outputs": [],
            "synthesis": "answer",
            "synthesis_streamed": False,
            "citations": None,
            "usage": {},
            "timings": {},
        }

    monkeypatch.setattr("palimind.generative.responder.generate_response_stream", fake_description)
    monkeypatch.setattr(moe_pkg, "run_moe_pipeline", fake_pipeline)

    async def main():
        response = await llm_stream.moe_mode_stream(
            "what does this chart show?",
            None,
            None,
            None,
            None,
            "http://x",
            "vision-model",
            Path("/nonexistent"),
            "off",
            image_paths=["/tmp/chart.png"],
        )
        return [chunk async for chunk in response.body_iterator]

    asyncio.run(main())

    assert captured["images"] == ["/tmp/chart.png"]
    assert "IMAGE DESCRIPTION" in captured["attachment_context"]
    assert "quarterly revenue" in captured["attachment_context"]


def test_moe_stream_uses_attachments_and_replaces_streamed_answer(monkeypatch) -> None:
    import palimind.llm.mixture_of_expert as moe_pkg

    captured: dict = {}

    async def fake_pipeline(**kwargs):
        captured.update(kwargs)
        return {
            "plan": [],
            "outputs": [],
            "synthesis": "final answer",
            "synthesis_streamed": True,
            "citations": None,
            "usage": {},
            "timings": {},
        }

    monkeypatch.setattr(moe_pkg, "run_moe_pipeline", fake_pipeline)

    async def main():
        response = await llm_stream.moe_mode_stream(
            "summarise the attachment",
            None,
            None,
            None,
            ["notes.md"],
            "http://x",
            "model",
            Path("/nonexistent"),
            "off",
            attachments=[{"name": "notes.txt", "kind": "text"}],
            attachment_context="[ATTACHMENTS]\nhello",
        )
        return [chunk async for chunk in response.body_iterator]

    events = _sse_events(asyncio.run(main()))

    assert captured["files_filter"] == ["notes.md"]
    assert captured["stream_synthesis"] is True
    assert "ATTACHMENT MANIFEST" in captured["attachment_context"]
    assert "hello" in captured["attachment_context"]
    assert any(
        event.get("type") == "answer_final" and event.get("text") == "final answer"
        for event in events
    )
    assert not any(
        event.get("type") == "token" and event.get("text") == "final answer" for event in events
    )
