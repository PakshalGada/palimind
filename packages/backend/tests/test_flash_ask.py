"""FlashAsk: router, deadline retrieval, extractive answers and the SSE path."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest


def _fake_embeddings(texts, _url=None, _model=None, root=None, **kwargs):  # noqa: ANN001
    return [[0.01 * ((sum(ord(c) for c in str(text)) % 7) + 1)] * 8 for text in texts]


@pytest.fixture(autouse=True)
def _clear_cache():
    from palimind.ask import flash

    flash.clear_flash_cache()
    yield
    flash.clear_flash_cache()


@pytest.fixture()
def kb(tmp_path: Path, monkeypatch) -> Path:
    from palimind.core import embedder
    from palimind.rag import indexing

    monkeypatch.setattr(indexing, "generate_embeddings_batch", _fake_embeddings)
    monkeypatch.setattr(embedder, "generate_embeddings_batch", _fake_embeddings)
    root = tmp_path / "kb"
    root.mkdir()
    indexing.initialize_index(root)
    return root


def test_router_classifies_lookup_explain_and_compare() -> None:
    from palimind.ask.router import classify_query

    assert classify_query("How long are audit logs retained?")["kind"] == "lookup"
    assert classify_query("Why did revenue grow in 2023?")["kind"] == "explain"
    assert classify_query("Compare the 2024 and 2025 policies")["kind"] == "compare"
    assert classify_query("Who signed it? What date?")["kind"] == "compare"
    assert classify_query("How long are audit logs retained?")["limit"] == 3


def test_index_fingerprint_changes_after_indexing(kb: Path) -> None:
    from palimind.ask.flash import index_fingerprint
    from palimind.rag.indexing import update_index

    before = index_fingerprint(kb, force=True)
    (kb / "policy.md").write_text("# Retention\n\nSeven years.\n", encoding="utf-8")
    update_index(kb)
    assert index_fingerprint(kb, force=True) != before


def test_fast_ask_returns_extractive_answer_and_caches(kb: Path) -> None:
    from palimind.ask.flash import fast_ask
    from palimind.rag.indexing import update_index

    (kb / "policy.md").write_text(
        "# Data Retention\n\nAudit logs are retained for seven years.\n",
        encoding="utf-8",
    )
    update_index(kb)

    packet = fast_ask(
        kb,
        "How long are audit logs retained?",
        ollama_url="http://localhost:11434",
        embed_model="bge-m3",
    )

    assert packet["kind"] == "lookup"
    assert packet["instant"] is not None
    assert "seven years" in packet["instant"]["text"]
    assert "[1]" in packet["instant"]["text"]
    assert packet["context"]["results"]
    assert packet["context"]["timings"]["retrieve_ms"] >= 0
    assert packet["cached"] is False

    again = fast_ask(
        kb,
        "How long are audit logs retained?",
        ollama_url="http://localhost:11434",
        embed_model="bge-m3",
    )
    assert again["cached"] is True


def test_extractive_answer_strips_section_headings() -> None:
    from palimind.ask.flash import _extractive_answer

    results = [
        {
            "file_path": "policy.md",
            "section_title": "Data Retention",
            "content": "Data Retention\nAudit logs are retained for seven years.",
        }
    ]

    best = _extractive_answer("How long are audit logs retained?", results)

    assert best is not None
    assert best["sentence"].startswith("Audit logs are retained")
    assert "Data Retention\n" not in best["sentence"]


def test_compression_keeps_the_sentence_with_the_number() -> None:
    from palimind.ask.flash import _compress_result

    result = {
        "file_path": "report.md",
        "content": (
            "The company was founded in 1999. It has offices in three countries. "
            "Revenue reached 4.2 billion in 2023. The team is based in Berlin. "
            "Headcount grew steadily. The outlook is positive."
        ),
    }

    compressed = _compress_result("What was revenue in 2023?", result, max_sentences=1)

    assert "4.2 billion" in compressed["content"]
    assert "founded in 1999" not in compressed["content"]


def test_fast_retrieve_uses_keyword_lane_without_embeddings(kb: Path, monkeypatch) -> None:
    from palimind.ask import flash
    from palimind.rag.indexing import update_index

    (kb / "policy.md").write_text(
        "# Retention\n\nAudit logs are retained for seven years.\n", encoding="utf-8"
    )
    update_index(kb)
    monkeypatch.setattr(flash, "_embed_query", lambda *a, **k: None)

    context = flash.fast_retrieve(
        kb,
        "audit logs retained",
        ollama_url="http://localhost:11434",
        embed_model="bge-m3",
    )

    assert context["results"]
    assert "seven years" in " ".join(r.get("content", "") for r in context["results"])
    assert any("deadline" in err for err in context["errors"]) or context["results"]


def test_stream_answers_lookups_without_a_model_call(kb: Path, monkeypatch) -> None:
    from palimind.ask import stream as stream_mod

    packet = {
        "kind": "lookup",
        "instant": {
            "text": "Audit logs are retained for seven years. — policy.md [1]",
            "marker": 1,
            "score": 0.9,
        },
        "context": {
            "content": "--- Document: policy.md ---\nAudit logs are retained for seven years.",
            "results": [
                {
                    "file_path": "policy.md",
                    "section_title": "Retention",
                    "content": "Audit logs are retained for seven years.",
                    "page_number": None,
                    "chunk_db_id": 1,
                }
            ],
            "sources": ["policy.md"],
            "errors": [],
        },
        "output_tokens": 220,
        "confidence": 0.9,
        "cached": False,
        "timings": {"retrieve_ms": 12.0},
    }
    monkeypatch.setattr(stream_mod, "fast_ask", lambda *a, **k: packet)
    monkeypatch.setattr(stream_mod, "append_message_to_session", lambda *a, **k: None)

    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(stream_mod, "background_update_memory", _noop)

    async def run():
        response = await stream_mod.flash_ask_stream(
            "How long are audit logs retained?",
            "s1",
            [],
            None,
            "http://localhost:11434",
            "any-model",
            kb,
        )
        return [chunk async for chunk in response.body_iterator]

    chunks = asyncio.run(run())
    joined = "".join(chunks)
    events = [
        json.loads(chunk[6:])
        for chunk in chunks
        if chunk.startswith("data: ")
    ]

    assert "seven years" in joined
    assert any(event.get("type") == "citations" for event in events)
    assert any(event.get("type") == "citation_map" for event in events)
    assert any(event.get("type") == "ask_timings" for event in events)
    assert any(event.get("type") == "done" for event in events)
    assert any("no model call" in str(event.get("text", "")) for event in events)


def test_stream_answer_cache_serves_repeat_question(kb: Path, monkeypatch) -> None:
    from palimind.ask import stream as stream_mod
    from palimind.generative import responder

    packet = {
        "kind": "explain",
        "instant": None,
        "context": {
            "content": "--- Document: policy.md ---\nAudit logs are retained for seven years.",
            "results": [
                {
                    "file_path": "policy.md",
                    "section_title": "Retention",
                    "content": "Audit logs are retained for seven years.",
                    "page_number": None,
                    "chunk_db_id": 1,
                }
            ],
            "sources": ["policy.md"],
            "errors": [],
        },
        "output_tokens": 360,
        "confidence": 0.5,
        "cached": False,
        "timings": {"retrieve_ms": 10.0},
    }
    monkeypatch.setattr(stream_mod, "fast_ask", lambda *a, **k: packet)
    monkeypatch.setattr(stream_mod, "append_message_to_session", lambda *a, **k: None)

    calls = {"count": 0}

    def fake_stream(*args, **kwargs):
        calls["count"] += 1
        return iter(["Audit logs are kept for seven years [1]."])

    monkeypatch.setattr(responder, "generate_response_stream", fake_stream)

    async def run():
        response = await stream_mod.flash_ask_stream(
            "How long are audit logs retained?",
            None,
            [],
            None,
            "http://localhost:11434",
            "any-model",
            kb,
        )
        return [chunk async for chunk in response.body_iterator]

    first = "".join(asyncio.run(run()))
    second = "".join(asyncio.run(run()))

    assert "Audit logs are kept" in first
    assert "Answer cache hit" in second
    assert calls["count"] == 1


def test_should_speculate_only_on_weak_answers() -> None:
    from palimind.ask.speculate import should_speculate

    assert should_speculate({"kind": "compare", "confidence": 0.9}) is True
    assert should_speculate({"kind": "explain", "confidence": 0.2}) is True
    assert should_speculate({"kind": "explain", "confidence": 0.8}) is False
    assert should_speculate({"kind": "lookup", "confidence": 0.2}) is False
    assert should_speculate({"kind": "explain", "confidence": 0.2, "instant": {}}) is False


def test_deep_must_add_sources_to_be_materially_better() -> None:
    from palimind.ask.speculate import is_materially_better

    fast = {
        "results": [
            {"file_path": "a.md", "content": "Revenue was 4.2 billion in 2023."}
        ]
    }
    same = {
        "results": [
            {"file_path": "a.md", "content": "Revenue was 4.2 billion in 2023."}
        ]
    }
    better = {
        "results": [
            {"file_path": "a.md", "content": "Revenue was 4.2 billion in 2023."},
            {"file_path": "b.md", "content": "Revenue grew 12 percent in 2023."},
            {"file_path": "c.md", "content": "The 2023 revenue outlook is 4.8 billion."},
        ]
    }

    assert is_materially_better(fast, same, "What was revenue in 2023?") is False
    assert is_materially_better(fast, better, "What was revenue in 2023?") is True


def test_speculative_restart_uses_deep_context(kb: Path, monkeypatch) -> None:
    from palimind.ask import stream as stream_mod
    from palimind.generative import responder

    fast_context = {
        "content": "--- Document: a.md ---\nRevenue was 4.2 billion in 2023.",
        "results": [
            {
                "file_path": "a.md",
                "section_title": "Revenue",
                "content": "Revenue was 4.2 billion in 2023.",
                "chunk_db_id": 1,
            }
        ],
        "sources": ["a.md"],
        "errors": [],
    }
    deep = {
        "results": [
            {
                "file_path": "a.md",
                "section_title": "Revenue",
                "content": "Revenue was 4.2 billion in 2023.",
                "chunk_db_id": 1,
            },
            {
                "file_path": "b.md",
                "section_title": "Growth",
                "content": "Revenue grew 12 percent in 2023.",
                "chunk_db_id": 2,
            },
            {
                "file_path": "c.md",
                "section_title": "Outlook",
                "content": "The 2023 revenue outlook is 4.8 billion.",
                "chunk_db_id": 3,
            },
        ],
        "sources": ["a.md", "b.md", "c.md"],
        "errors": [],
    }
    packet = {
        "kind": "explain",
        "instant": None,
        "context": fast_context,
        "context_tokens": 500,
        "output_tokens": 360,
        "confidence": 0.2,
        "cached": False,
        "timings": {"retrieve_ms": 10.0},
    }
    monkeypatch.setattr(stream_mod, "fast_ask", lambda *a, **k: packet)
    monkeypatch.setattr(stream_mod, "deep_context", lambda *a, **k: deep)
    monkeypatch.setattr(stream_mod, "append_message_to_session", lambda *a, **k: None)

    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(stream_mod, "background_update_memory", _noop)
    prompts: list[str] = []

    def fake_stream(*args, **kwargs):
        prompt = args[0]
        prompts.append(prompt)
        if "Outlook" in prompt:
            return iter(["DEEP [3]"])
        time.sleep(0.12)
        return iter(["FAST [1]"])

    monkeypatch.setattr(responder, "generate_response_stream", fake_stream)

    async def run():
        response = await stream_mod.flash_ask_stream(
            "What was revenue in 2023?",
            None,
            [],
            None,
            "http://localhost:11434",
            "any-model",
            kb,
        )
        return [chunk async for chunk in response.body_iterator]

    chunks = asyncio.run(run())
    joined = "".join(chunks)

    assert "DEEP [3]" in joined
    assert "FAST [1]" not in joined
    assert len(prompts) == 2
    assert "Outlook" in prompts[1]
    assert any("restarting" in str(chunk) for chunk in chunks)


def test_no_restart_when_deep_is_not_better(kb: Path, monkeypatch) -> None:
    from palimind.ask import stream as stream_mod
    from palimind.generative import responder

    context = {
        "content": "--- Document: a.md ---\nRevenue was 4.2 billion in 2023.",
        "results": [
            {
                "file_path": "a.md",
                "section_title": "Revenue",
                "content": "Revenue was 4.2 billion in 2023.",
                "chunk_db_id": 1,
            }
        ],
        "sources": ["a.md"],
        "errors": [],
    }
    packet = {
        "kind": "explain",
        "instant": None,
        "context": context,
        "context_tokens": 500,
        "output_tokens": 360,
        "confidence": 0.2,
        "cached": False,
        "timings": {"retrieve_ms": 10.0},
    }
    monkeypatch.setattr(stream_mod, "fast_ask", lambda *a, **k: packet)
    monkeypatch.setattr(stream_mod, "deep_context", lambda *a, **k: context)
    monkeypatch.setattr(stream_mod, "append_message_to_session", lambda *a, **k: None)

    async def _noop(*a, **k):
        return None

    monkeypatch.setattr(stream_mod, "background_update_memory", _noop)
    calls = {"count": 0}

    def fake_stream(*args, **kwargs):
        calls["count"] += 1
        return iter(["FAST [1]"])

    monkeypatch.setattr(responder, "generate_response_stream", fake_stream)

    async def run():
        response = await stream_mod.flash_ask_stream(
            "What was revenue in 2023?",
            None,
            [],
            None,
            "http://localhost:11434",
            "any-model",
            kb,
        )
        return [chunk async for chunk in response.body_iterator]

    chunks = asyncio.run(run())
    joined = "".join(chunks)

    assert "FAST [1]" in joined
    assert calls["count"] == 1



def test_lookup_early_exits_before_embedding(kb: Path, monkeypatch) -> None:
    from palimind.ask import flash
    from palimind.rag.indexing import update_index

    (kb / "policy.md").write_text(
        "# Data Retention\n\nAudit logs are retained for seven years.\n",
        encoding="utf-8",
    )
    update_index(kb)

    def _forbidden(*args, **kwargs):  # noqa: ANN002, ANN003
        raise AssertionError("early lookup must not call the embedding model")

    monkeypatch.setattr(flash, "_embed_query", _forbidden)

    packet = flash.fast_ask(
        kb,
        "How long are audit logs retained?",
        ollama_url="http://localhost:11434",
        embed_model="bge-m3",
    )

    assert packet["early_exit"] is True
    assert packet["instant"] is not None
    assert "seven years" in packet["instant"]["text"]
    assert packet["timings"]["fts_ms"] >= 0
    assert packet["timings"]["embed_ms"] == 0
    assert packet["timings"]["vector_ms"] == 0


def test_full_path_records_stage_timings(kb: Path) -> None:
    from palimind.ask.flash import fast_ask
    from palimind.rag.indexing import update_index

    (kb / "policy.md").write_text(
        "# Access\n\nProduction access requires multi-factor authentication.\n",
        encoding="utf-8",
    )
    update_index(kb)

    packet = fast_ask(
        kb,
        "Why does production access require authentication?",
        ollama_url="http://localhost:11434",
        embed_model="bge-m3",
    )

    assert packet["early_exit"] is False
    for key in ("fts_ms", "summary_ms", "embed_ms", "vector_ms", "compress_ms", "retrieve_ms"):
        assert key in packet["timings"]
        assert packet["timings"][key] >= 0


def test_real_retrieval_context_reaches_the_model_prompt(kb: Path, monkeypatch) -> None:
    from palimind.ask import stream as stream_mod
    from palimind.generative import responder
    from palimind.rag.indexing import update_index

    (kb / "policy.md").write_text(
        "# Data Retention\n\nAudit logs are retained for seven years.\n",
        encoding="utf-8",
    )
    update_index(kb)

    monkeypatch.setattr(
        stream_mod,
        "load_config",
        lambda _root: {
            "embed_model": "bge-m3",
            "num_ctx": 8192,
            "ask_fast_deadline_ms": 220,
            "ask_speculate": False,
        },
    )
    monkeypatch.setattr(stream_mod, "append_message_to_session", lambda *a, **k: None)
    captured: dict = {}

    def fake_stream(*args, **kwargs):
        captured["prompt"] = args[0]
        captured["kwargs"] = kwargs
        return iter(["Audit logs are kept seven years [1]."])

    monkeypatch.setattr(responder, "generate_response_stream", fake_stream)

    async def run():
        response = await stream_mod.flash_ask_stream(
            "Why are audit logs retained?",
            None,
            [],
            None,
            "http://localhost:11434",
            "any-model",
            kb,
        )
        return [chunk async for chunk in response.body_iterator]

    chunks = asyncio.run(run())
    events = [json.loads(chunk[6:]) for chunk in chunks if chunk.startswith("data: ")]

    assert "<documents" in captured["prompt"]
    assert "seven years" in captured["prompt"]
    assert "Audit logs are kept seven years" in "".join(chunks)
    assert any(event.get("type") == "citations" for event in events)
    assert any(event.get("type") == "citation_map" for event in events)
    timings = [event for event in events if event.get("type") == "ask_timings"]
    assert timings and "stages" in timings[-1]


def test_warm_scheduler_deduplicates_and_cleans_up(monkeypatch) -> None:
    from palimind.ask import warm

    calls: list[str] = []

    def fake_warm(root):  # noqa: ANN001
        calls.append(str(root))
        time.sleep(0.02)

    monkeypatch.setattr(warm, "warm_space", fake_warm)

    async def run():
        warm.schedule_warm(Path("/tmp/palimind-warm-test"))
        warm.schedule_warm(Path("/tmp/palimind-warm-test"))
        assert len(warm._TASKS) <= 1
        await asyncio.sleep(0.12)
        assert warm._TASKS == {}
        warm.schedule_warm(Path("/tmp/palimind-warm-test"))
        await asyncio.sleep(0.12)
        assert warm._TASKS == {}

    asyncio.run(run())
    assert calls == ["/tmp/palimind-warm-test", "/tmp/palimind-warm-test"]


def test_transient_token_events_are_not_persisted(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    from palimind.events import hub, store

    asyncio.run(hub.publish("stream-test", {"type": "token", "text": "a"}, persist=False))
    assert store.latest_id("stream-test") == 0

    asyncio.run(hub.publish("stream-test", {"type": "done"}, persist=True))
    assert store.latest_id("stream-test") > 0

def test_caches_stay_bounded_under_many_queries(kb: Path) -> None:
    from palimind.ask import flash
    from palimind.rag.indexing import update_index

    (kb / "policy.md").write_text(
        "# Retention\n\nAudit logs are retained for seven years.\n", encoding="utf-8"
    )
    update_index(kb)
    flash.clear_flash_cache(fingerprints=True)

    for index in range(300):
        flash.fast_ask(
            kb,
            f"unknown topic number {index}",
            ollama_url="http://localhost:11434",
            embed_model="bge-m3",
            deadline_ms=60,
        )

    assert len(flash._CACHE) <= flash._CACHE_MAX
    assert len(flash._ANSWER_CACHE) <= flash._ANSWER_MAX
    assert len(flash._FINGERPRINTS) <= 64


def test_ask_fast_routes_to_flash_stream(tmp_path: Path, monkeypatch) -> None:
    from fastapi.responses import StreamingResponse
    from fastapi.testclient import TestClient

    import palimind.api_server as server
    import palimind.ask.stream as ask_stream
    from palimind.opencode import router

    root = tmp_path / "space"
    (root / ".palimind").mkdir(parents=True)
    monkeypatch.setattr(server.state, "active_field", root)
    monkeypatch.setattr(
        router, "resolve_model", lambda *a, **k: ("model", "http://localhost:11434", "")
    )

    async def fake_flash(*args, **kwargs):  # noqa: ANN002, ANN003
        async def gen():
            yield 'data: {"type": "token", "text": "FLASH_OK"}\n\n'
            yield 'data: {"type": "done"}\n\n'

        return StreamingResponse(gen(), media_type="text/event-stream")

    monkeypatch.setattr(ask_stream, "flash_ask_stream", fake_flash)

    client = TestClient(server.app)
    response = client.get(
        "/api/chat?q=hello&chat_mode=document&rag_mode=fast&scope=field"
    )

    assert response.status_code == 200
    assert "FLASH_OK" in response.text


def test_stream_model_path_caps_output_and_disables_thinking(kb: Path, monkeypatch) -> None:
    from palimind.ask import stream as stream_mod
    from palimind.generative import responder

    packet = {
        "kind": "explain",
        "instant": None,
        "context": {
            "content": "--- Document: policy.md ---\nAudit logs are retained for seven years.",
            "results": [
                {
                    "file_path": "policy.md",
                    "section_title": "Retention",
                    "content": "Audit logs are retained for seven years.",
                    "page_number": None,
                    "chunk_db_id": 1,
                }
            ],
            "sources": ["policy.md"],
            "errors": [],
        },
        "output_tokens": 360,
        "confidence": 0.5,
        "cached": False,
        "timings": {"retrieve_ms": 10.0},
    }
    monkeypatch.setattr(stream_mod, "fast_ask", lambda *a, **k: packet)
    monkeypatch.setattr(stream_mod, "append_message_to_session", lambda *a, **k: None)

    captured: dict = {}

    def fake_stream(*args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return iter(["Audit logs are kept for seven years [1]."])

    monkeypatch.setattr(responder, "generate_response_stream", fake_stream)

    async def run():
        response = await stream_mod.flash_ask_stream(
            "How long are audit logs retained?",
            None,
            [],
            None,
            "http://localhost:11434",
            "any-model",
            kb,
        )
        return [chunk async for chunk in response.body_iterator]

    chunks = asyncio.run(run())
    joined = "".join(chunks)

    assert captured["kwargs"]["num_predict"] == 360
    assert captured["kwargs"]["think"] is False
    assert captured["kwargs"]["keep_alive"] == "30m"
    assert "Audit logs are kept" in joined
    assert any("ask_timings" in chunk for chunk in chunks)
