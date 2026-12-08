"""Tests for the MoE v2 pipeline: sparse routing, experts, critic, synthesizer.

All model calls are mocked; no network is used.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from palimind.llm.mixture_of_expert import critic_v2, experts_v2, pipeline_v2, router_v2
from palimind.llm.mixture_of_expert.expert_registry import (
    ExpertDefinition,
    ExpertRegistry,
    load_expert_registry,
)
from palimind.llm.mixture_of_expert.router_v2 import RouterDecision


@pytest.fixture(autouse=True)
def _no_network_concurrency_probe(monkeypatch):
    """Keep tests off /api/ps and out of the RAM heuristic."""
    monkeypatch.setattr(pipeline_v2, "_max_concurrency", lambda *args, **kwargs: 2)


def _registry() -> ExpertRegistry:
    return ExpertRegistry(
        version=1,
        experts={
            "generalist": ExpertDefinition("generalist", "Generalist", "be useful"),
            "reasoner": ExpertDefinition("reasoner", "Reasoner", "be rigorous"),
            "engineer": ExpertDefinition("engineer", "Engineer", "write code"),
            "researcher": ExpertDefinition("researcher", "Researcher", "check facts"),
            "skeptic": ExpertDefinition("skeptic", "Skeptic", "find risks"),
        },
    )


def _decision(
    complexity: str = "moderate",
    ids: tuple[str, ...] = ("generalist",),
    *,
    critic: bool = False,
    tools: tuple[str, ...] = ("none",),
) -> RouterDecision:
    weights = router_v2.normalize_weights({expert_id: 1.0 for expert_id in ids})
    return RouterDecision(
        complexity=complexity,
        task_types=["other"],
        selected_experts=[
            {"id": expert_id, "weight": weights[expert_id], "reason": "test"} for expert_id in ids
        ],
        needs_critic=critic,
        needs_tools=list(tools),
    )


# ── router ────────────────────────────────────────────────────────────────


def _router_llm(payload: str):
    def fake(messages, model, url, **kwargs):
        return {"content": payload, "tool_calls": [], "usage": {"prompt_tokens": 3}}

    return fake


def test_router_valid_decision_is_normalized() -> None:
    payload = json.dumps(
        {
            "complexity": "complex",
            "task_types": ["coding", "reasoning"],
            "selected_experts": [
                {"id": "engineer", "weight": 3, "reason": "code"},
                {"id": "reasoner", "weight": 1, "reason": "proof"},
                {"id": "unknown", "weight": 9, "reason": "not real"},
            ],
            "needs_critic": True,
            "needs_tools": ["code_exec", "search"],
            "rationale": "needs code and evidence",
        }
    )
    decision, usage = router_v2.route_request(
        "debug this and prove it",
        _registry(),
        ollama_url="http://x",
        model="m",
        llm_fn=_router_llm(payload),
        use_cache=False,
    )
    assert decision.complexity == "complex"
    assert decision.expert_ids == ["engineer", "reasoner"]
    assert abs(sum(entry["weight"] for entry in decision.selected_experts) - 1.0) < 1e-6
    assert decision.needs_critic is True
    assert decision.needs_tools == ["code_exec", "search"]
    assert usage == {"prompt_tokens": 3}


def test_router_truncates_trivial_to_one_expert_and_drops_critic() -> None:
    payload = json.dumps(
        {
            "complexity": "trivial",
            "task_types": ["other"],
            "selected_experts": [
                {"id": "generalist", "weight": 1, "reason": "direct"},
                {"id": "reasoner", "weight": 5, "reason": "extra"},
            ],
            "needs_critic": True,
            "needs_tools": ["none"],
        }
    )
    decision, _ = router_v2.route_request(
        "hello",
        _registry(),
        ollama_url="http://x",
        model="m",
        llm_fn=_router_llm(payload),
        use_cache=False,
    )
    assert len(decision.selected_experts) == 1
    assert decision.needs_critic is False


def test_router_repairs_invalid_json_then_falls_back() -> None:
    calls: list[str] = []

    def fake(messages, model, url, **kwargs):
        calls.append(messages[0]["content"])
        return {"content": "not json", "tool_calls": [], "usage": {}}

    decision, _ = router_v2.route_request(
        "write a python script for me",
        _registry(),
        ollama_url="http://x",
        model="m",
        llm_fn=fake,
        use_cache=False,
    )
    assert len(calls) == 2  # one repair attempt
    assert decision.fallback is True
    assert decision.expert_ids  # always usable
    assert "Router fallback" in decision.rationale


def test_router_validation_rejects_unknown_experts() -> None:
    payload = json.dumps(
        {
            "complexity": "moderate",
            "task_types": ["other"],
            "selected_experts": [{"id": "ghost", "weight": 1}],
            "needs_critic": False,
            "needs_tools": ["none"],
        }
    )
    decision, _ = router_v2.route_request(
        "anything",
        _registry(),
        ollama_url="http://x",
        model="m",
        llm_fn=_router_llm(payload),
        use_cache=False,
    )
    assert decision.fallback is True


def test_router_exploration_picks_underused_expert() -> None:
    class Always:
        def random(self) -> float:
            return 0.0

    decision = _decision("moderate", ("reasoner",))
    explored = router_v2.maybe_explore(
        decision, _registry(), rate=1.0, rng=Always(), health=router_v2.RouterHealth()
    )
    assert len(explored.selected_experts) == 2
    assert "reasoner" in explored.expert_ids
    assert any(entry["reason"] == "exploration" for entry in explored.selected_experts)


def test_registry_workspace_override_adds_expert(tmp_path) -> None:
    override_dir = tmp_path / ".palimind"
    override_dir.mkdir()
    (override_dir / "moe_experts.json").write_text(
        json.dumps(
            {
                "version": 2,
                "experts": [
                    {
                        "id": "tutor",
                        "name": "Tutor",
                        "specialty": "Teach step by step.",
                        "tools": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    registry = load_expert_registry(tmp_path)
    assert "tutor" in registry.experts
    assert registry.version == 2


# ── experts ───────────────────────────────────────────────────────────────


def _expert() -> ExpertDefinition:
    return ExpertDefinition("reasoner", "Reasoner", "be rigorous")


def test_parse_expert_output_structured_json() -> None:
    result = experts_v2.parse_expert_output(
        json.dumps(
            {
                "answer": "42",
                "key_points": ["six times seven"],
                "assumptions": ["base 10"],
                "uncertainties": [],
                "confidence": 1.5,
                "confidence_reason": "arithmetic",
            }
        ),
        _expert(),
    )
    assert result["status"] == "ok"
    assert result["answer"] == "42"
    assert result["confidence"] == 1.0
    assert result["key_points"] == ["six times seven"]


def test_parse_expert_output_keeps_unstructured_text_at_low_confidence() -> None:
    result = experts_v2.parse_expert_output("plain prose answer", _expert())
    assert result["status"] == "ok"
    assert result["answer"] == "plain prose answer"
    assert result["confidence"] <= 0.5
    assert result["uncertainties"]


def test_parse_expert_output_marks_runtime_failure() -> None:
    result = experts_v2.parse_expert_output("[Agent 1 timed out]", _expert())
    assert result["status"] == "failed"
    assert result["error"]


def test_expert_timeout_is_isolated() -> None:
    def slow_runner(*args, **kwargs):
        time.sleep(0.2)
        return json.dumps({"answer": "late", "confidence": 1.0})

    result = asyncio.run(
        experts_v2.run_expert(
            _expert(),
            "q",
            agent_id=1,
            worker_model="m",
            ollama_url="http://x",
            agent_runner=slow_runner,
            timeout=0.02,
        )
    )
    assert result["status"] == "failed"
    assert "timed out" in result["error"]


def test_expert_uses_config_and_strict_tool_pack() -> None:
    captured: dict = {}

    def runner(agent_id, sub_task, model, url, *args, **kwargs):
        captured.update({"sub_task": sub_task, "model": model, **kwargs})
        return json.dumps({"answer": "done", "confidence": 0.9})

    expert = ExpertDefinition(
        "engineer", "Engineer", "Write code", model="special-model", tools=("run_python",)
    )
    result = asyncio.run(
        experts_v2.run_expert(
            expert,
            "q",
            agent_id=1,
            worker_model="default-worker",
            ollama_url="http://x",
            agent_runner=runner,
        )
    )
    assert result["status"] == "ok"
    assert captured["model"] == "special-model"
    assert captured["sub_task"]["restrict_tools"] is True
    assert captured["sub_task"]["tools"] == ["run_python"]
    assert "Write code" in captured["extra_system_prompt"]


def test_expert_retries_after_failure() -> None:
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return json.dumps({"answer": "recovered", "confidence": 0.8})

    result = asyncio.run(
        experts_v2.run_expert_with_retries(
            _expert(),
            "q",
            agent_id=1,
            worker_model="m",
            ollama_url="http://x",
            agent_runner=flaky,
            retries=1,
            backoff=0.0,
        )
    )
    assert calls["n"] == 2
    assert result["status"] == "ok"
    assert result["answer"] == "recovered"


def test_expert_repairs_unstructured_output_once() -> None:
    calls = {"n": 0}

    def prose_then_json(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return "plain prose"
        return json.dumps({"answer": "structured", "confidence": 0.9})

    result = asyncio.run(
        experts_v2.run_expert_with_retries(
            _expert(),
            "q",
            agent_id=1,
            worker_model="m",
            ollama_url="http://x",
            agent_runner=prose_then_json,
            retries=1,
            backoff=0.0,
        )
    )
    assert calls["n"] == 2
    assert result["answer"] == "structured"
    assert result["confidence"] == 0.9


# ── critic ────────────────────────────────────────────────────────────────


def test_critic_normalizes_and_marks_refinement() -> None:
    payload = json.dumps(
        {
            "per_expert": [
                {"id": "reasoner", "verdict": "major_issues", "issues": ["bad math"]},
                {"id": "ghost", "verdict": "sound"},
            ],
            "agreements": ["both mention X"],
            "conflicts": [
                {
                    "point": "the value",
                    "positions": {"reasoner": "41", "generalist": "42"},
                    "better_supported": "generalist",
                    "why": "shown arithmetic",
                }
            ],
            "gaps": ["no source"],
            "overall_risk": "high",
        }
    )

    def fake(messages, model, url, **kwargs):
        return {"content": payload, "usage": {"prompt_tokens": 5}}

    critic = critic_v2.run_critic(
        "q",
        [{"id": "reasoner", "name": "R", "answer": "41", "confidence": 0.9}],
        model="m",
        ollama_url="http://x",
        llm_fn=fake,
    )
    assert [item["id"] for item in critic["per_expert"]] == ["reasoner"]
    assert critic["conflicts"][0]["better_supported"] == "generalist"
    assert critic_v2.critic_needs_refinement(critic) is True


def test_critic_invalid_json_falls_back_safely() -> None:
    critic = critic_v2.run_critic(
        "q",
        [{"id": "reasoner", "name": "R", "answer": "a", "confidence": 0.5}],
        model="m",
        ollama_url="http://x",
        llm_fn=lambda *args, **kwargs: {"content": "nope", "usage": {}},
    )
    assert critic["fallback"] is True
    assert critic["overall_risk"] == "medium"


# ── synthesizer prompt ────────────────────────────────────────────────────


def test_synthesizer_prompt_includes_experts_weights_and_critic() -> None:
    results = [
        {
            "id": "reasoner",
            "name": "Reasoner",
            "status": "ok",
            "answer": "Use a hash map.",
            "confidence": 0.8,
            "confidence_reason": "standard",
            "weight": 0.6,
            "key_points": ["O(n)"],
            "assumptions": [],
            "uncertainties": ["input size"],
        },
        {
            "id": "engineer",
            "name": "Engineer",
            "status": "ok",
            "answer": "Here is the code.",
            "confidence": 0.7,
            "confidence_reason": "tested",
            "weight": 0.4,
            "key_points": [],
            "assumptions": ["Python 3.12"],
            "uncertainties": [],
        },
    ]
    critic = {
        "per_expert": [],
        "agreements": ["both agree"],
        "conflicts": [{"point": "complexity", "positions": {"reasoner": "O(n)"}, "why": "x"}],
        "gaps": ["no benchmark"],
        "overall_risk": "medium",
    }
    prompt = pipeline_v2.build_synthesizer_prompt("q", results, critic)
    assert "routing weight 0.600" in prompt
    assert "Use a hash map." in prompt
    assert "Here is the code." in prompt
    assert "overall_risk" in prompt
    assert "no benchmark" in prompt


# ── pipeline integration ──────────────────────────────────────────────────


def _structured(expert_id: str, answer: str = "answer") -> dict:
    return {
        "id": expert_id,
        "name": expert_id.title(),
        "model": "worker",
        "status": "ok",
        "answer": answer,
        "key_points": [],
        "assumptions": [],
        "uncertainties": [],
        "confidence": 0.8,
        "confidence_reason": "test",
        "error": "",
        "latency": 0.01,
        "usage": {"prompt_tokens": 2, "completion_tokens": 3},
    }


def test_pipeline_runs_experts_in_parallel(monkeypatch) -> None:
    monkeypatch.setattr(
        pipeline_v2,
        "route_request",
        lambda *a, **k: (_decision("moderate", ("reasoner", "engineer")), {}),
    )
    monkeypatch.setattr(pipeline_v2, "_max_concurrency", lambda *a, **k: 2)
    monkeypatch.setattr(pipeline_v2, "run_critic", lambda *a, **k: {})
    starts: list[float] = []

    async def fake_expert(expert, query, **kwargs):
        starts.append(time.monotonic())
        await asyncio.sleep(0.08)
        return _structured(expert.id)

    monkeypatch.setattr(pipeline_v2, "run_expert_with_retries", fake_expert)

    def fake_llm(messages, model, url, **kwargs):
        return {"content": "final synthesis", "usage": {}}

    monkeypatch.setattr(pipeline_v2, "llm_chat_safe", fake_llm)

    result = asyncio.run(
        pipeline_v2.run_moe_pipeline_v2(
            "compare two designs", "http://x", "orch", "worker", num_workers=2
        )
    )
    assert result["synthesis"] == "final synthesis"
    assert len(starts) == 2
    assert abs(starts[0] - starts[1]) < 0.05  # both started before either finished


def test_pipeline_fast_path_skips_critic_and_synthesizer(monkeypatch) -> None:
    monkeypatch.setattr(
        pipeline_v2,
        "route_request",
        lambda *a, **k: (_decision("trivial", ("generalist",)), {}),
    )
    monkeypatch.setattr(
        pipeline_v2,
        "run_expert_with_retries",
        lambda expert, query, **kwargs: _async_result(_structured(expert.id, "direct answer")),
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("critic/synthesizer must not run on the trivial fast path")

    monkeypatch.setattr(pipeline_v2, "run_critic", forbidden)
    monkeypatch.setattr(pipeline_v2, "build_synthesizer_prompt", forbidden)

    result = asyncio.run(pipeline_v2.run_moe_pipeline_v2("hello", "http://x", "orch", "worker"))
    assert result["synthesis"] == "direct answer"
    assert result["critic"] is None
    assert result["direct_answer"] is True


def _async_result(value):
    async def _inner():
        return value

    return _inner()


def test_pipeline_survives_one_failing_expert(monkeypatch) -> None:
    monkeypatch.setattr(
        pipeline_v2,
        "route_request",
        lambda *a, **k: (_decision("moderate", ("reasoner", "engineer")), {}),
    )
    monkeypatch.setattr(pipeline_v2, "_max_concurrency", lambda *a, **k: 2)
    monkeypatch.setattr(pipeline_v2, "run_critic", lambda *a, **k: None)

    async def fake_expert(expert, query, **kwargs):
        if expert.id == "engineer":
            return {
                **_structured("engineer"),
                "status": "failed",
                "answer": "",
                "error": "boom",
            }
        return _structured("reasoner", "good answer")

    monkeypatch.setattr(pipeline_v2, "run_expert_with_retries", fake_expert)
    monkeypatch.setattr(
        pipeline_v2,
        "llm_chat_safe",
        lambda *a, **k: {"content": "synthesized", "usage": {}},
    )

    result = asyncio.run(pipeline_v2.run_moe_pipeline_v2("q", "http://x", "orch", "worker"))
    assert result["synthesis"] == "synthesized"
    outputs = {item["agent_id"]: item["output"] for item in result["outputs"]}
    assert outputs[1] == "good answer"
    assert "error" in outputs[2]


def test_pipeline_all_experts_failing_returns_clear_message(monkeypatch) -> None:
    monkeypatch.setattr(
        pipeline_v2,
        "route_request",
        lambda *a, **k: (_decision("moderate", ("reasoner", "engineer")), {}),
    )
    monkeypatch.setattr(pipeline_v2, "_max_concurrency", lambda *a, **k: 2)

    async def fake_expert(expert, query, **kwargs):
        return {**_structured(expert.id), "status": "failed", "answer": "", "error": "boom"}

    monkeypatch.setattr(pipeline_v2, "run_expert_with_retries", fake_expert)
    result = asyncio.run(pipeline_v2.run_moe_pipeline_v2("q", "http://x", "orch", "worker"))
    assert "every selected expert failed" in result["synthesis"]
    assert result["critic"] is None


def test_pipeline_critic_and_debate_are_opt_in(monkeypatch) -> None:
    decision = _decision("complex", ("reasoner", "generalist"), critic=True)
    monkeypatch.setattr(pipeline_v2, "route_request", lambda *a, **k: (decision, {}))
    monkeypatch.setattr(pipeline_v2, "_max_concurrency", lambda *a, **k: 2)

    async def fake_expert(expert, query, **kwargs):
        return _structured(expert.id, f"{expert.id} answer")

    monkeypatch.setattr(pipeline_v2, "run_expert_with_retries", fake_expert)

    critic = {
        "per_expert": [],
        "agreements": [],
        "conflicts": [{"point": "x", "positions": {"reasoner": "a"}}],
        "gaps": [],
        "overall_risk": "medium",
    }
    calls = {"critic": 0, "debate": 0}
    monkeypatch.setattr(
        pipeline_v2,
        "run_critic",
        lambda *a, **k: calls.__setitem__("critic", calls["critic"] + 1) or critic,
    )

    async def fake_debate(*args, **kwargs):
        calls["debate"] += 1
        return args[1]

    monkeypatch.setattr(pipeline_v2, "run_debate_round", fake_debate)
    monkeypatch.setattr(
        pipeline_v2,
        "llm_chat_safe",
        lambda *a, **k: {"content": "final", "usage": {}},
    )

    result = asyncio.run(pipeline_v2.run_moe_pipeline_v2("complex q", "http://x", "orch", "worker"))
    assert calls == {"critic": 1, "debate": 1}
    assert result["critic"] is critic
    assert result["debate"] is True
    assert result["synthesis"] == "final"


def test_run_moe_pipeline_dispatches_v2_for_workspace(tmp_path, monkeypatch) -> None:
    from palimind.llm.mixture_of_expert import orchestrator

    called: dict = {}

    async def fake_v2(**kwargs):
        called.update(kwargs)
        return {"pipeline": "v2", "synthesis": "v2 answer"}

    monkeypatch.setattr(pipeline_v2, "run_moe_pipeline_v2", fake_v2)
    result = asyncio.run(
        orchestrator.run_moe_pipeline("q", "http://x", "orch", "worker", root=tmp_path)
    )
    assert result["pipeline"] == "v2"
    assert called["root"] == tmp_path


def test_run_moe_pipeline_stays_legacy_without_workspace(monkeypatch) -> None:
    from palimind.llm.mixture_of_expert import orchestrator

    monkeypatch.setattr(orchestrator, "_moe_pipeline_mode", lambda root: "legacy")
    monkeypatch.setattr(orchestrator, "run_agent", lambda *a, **k: "legacy output")
    monkeypatch.setattr(orchestrator, "MOE_VERIFY", False)
    monkeypatch.setattr(orchestrator, "MOE_MAX_CONCURRENCY", 1)
    monkeypatch.setattr(
        orchestrator,
        "route_query",
        lambda *a, **k: {
            "simple": True,
            "needs_web": False,
            "needs_docs": False,
            "needs_code": False,
            "needs_memory": False,
        },
    )
    result = asyncio.run(orchestrator.run_moe_pipeline("hello", "http://x", "orch", "worker"))
    assert result["synthesis"] == "legacy output"
    assert "pipeline" not in result


def test_eval_prompts_cover_all_categories() -> None:
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parents[3] / "scripts" / "moe_eval_prompts.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    assert len(rows) >= 20
    assert {row["category"] for row in rows} == {
        "coding",
        "reasoning",
        "factual",
        "creative",
    }


def test_pipeline_uses_real_expert_layer_with_fake_runtime(monkeypatch) -> None:
    monkeypatch.setattr(
        pipeline_v2,
        "route_request",
        lambda *a, **k: (_decision("moderate", ("reasoner", "engineer")), {}),
    )
    seen: list[dict] = []

    def fake_runner(agent_id, sub_task, model, url, *args, **kwargs):
        seen.append({"agent_id": agent_id, "sub_task": sub_task, **kwargs})
        return json.dumps(
            {
                "answer": f"answer from {sub_task['label']}",
                "key_points": ["k"],
                "confidence": 0.75,
            }
        )

    monkeypatch.setattr(experts_v2, "_default_agent_runner", fake_runner)
    monkeypatch.setattr(
        pipeline_v2,
        "llm_chat_safe",
        lambda *a, **k: {"content": "integrated synthesis", "usage": {}},
    )

    result = asyncio.run(pipeline_v2.run_moe_pipeline_v2("q", "http://x", "orch", "worker"))
    assert result["synthesis"] == "integrated synthesis"
    assert len(result["expert_results"]) == 2
    assert all(item["status"] == "ok" for item in result["expert_results"])
    assert all(call["sub_task"]["restrict_tools"] is True for call in seen)
    assert any("software engineer" in call["extra_system_prompt"].lower() for call in seen)


def test_pipeline_writes_trace_and_reports_router(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(
        pipeline_v2,
        "route_request",
        lambda *a, **k: (_decision("trivial", ("generalist",)), {"prompt_tokens": 1}),
    )
    monkeypatch.setattr(
        pipeline_v2,
        "run_expert_with_retries",
        lambda expert, query, **kwargs: _async_result(_structured(expert.id, "hi")),
    )
    result = asyncio.run(
        pipeline_v2.run_moe_pipeline_v2("hello", "http://x", "orch", "worker", root=tmp_path)
    )
    trace = result["trace"]
    assert trace["pipeline"] == "v2"
    assert trace["router"]["complexity"] == "trivial"
    assert "path" in trace
    assert (tmp_path / trace["path"]).exists()
