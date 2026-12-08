"""MoE v2 pipeline: Router → parallel experts → optional critic/debate → synthesizer.

The public entry point remains ``run_moe_pipeline`` in ``orchestrator.py``; this
module is the new implementation selected by the ``moe_pipeline`` config flag.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from palimind.llm.mixture_of_expert.critic_v2 import (
    critic_has_conflicts,
    critic_needs_refinement,
    run_critic,
)
from palimind.llm.mixture_of_expert.debate_v2 import run_debate_round
from palimind.llm.mixture_of_expert.expert_registry import (
    ExpertDefinition,
    load_expert_registry,
)
from palimind.llm.mixture_of_expert.experts_v2 import run_expert_with_retries
from palimind.llm.mixture_of_expert.llm import llm_chat_safe
from palimind.llm.mixture_of_expert.prompt_store import render_prompt
from palimind.llm.mixture_of_expert.router_v2 import (
    RouterDecision,
    route_request,
)
from palimind.llm.mixture_of_expert.tools import set_tool_context
from palimind.settings import (
    MOE_AGENT_TIMEOUT,
    MOE_ATTACHMENT_MAX_CHARS,
    MOE_EXPERT_OUTPUT_CHARS,
    MOE_HISTORY_MAX_CHARS,
    MOE_NUM_CTX,
    MOE_SYNTHESIS_INPUT_CHARS,
    MOE_V2_DEBATE,
    MOE_V2_EXPERT_RETRIES,
    MOE_V2_FAST_PATH,
    MOE_V2_MAX_EXPERTS,
    MOE_V2_MAX_TOKENS,
    MOE_V2_ROUTER_CACHE,
    MOE_V2_ROUTER_CACHE_TTL,
    MOE_V2_ROUTER_EXPLORATION,
    MOE_V2_TOTAL_TIMEOUT,
    MOE_V2_TRACE,
)

Event = dict[str, Any]


def _clip(text: str, limit: int, *, label: str = "content") -> str:
    value = str(text or "").strip()
    if limit <= 0 or len(value) <= limit:
        return value
    marker = f"\n\n… [{len(value) - limit} characters of {label} elided] …\n\n"
    budget = max(0, limit - len(marker))
    head = int(budget * 0.7)
    tail = max(0, budget - head)
    return f"{value[:head]}{marker}{value[-tail:] if tail else ''}"


def _usage_tokens(usage: dict[str, dict]) -> int:
    total = 0
    for entry in usage.values():
        if not isinstance(entry, dict):
            continue
        total += int(entry.get("prompt_tokens", 0) or 0)
        total += int(entry.get("completion_tokens", 0) or 0)
    return total


def _usage_sum(usage: dict[str, dict]) -> dict[str, int]:
    prompt = sum(int((entry or {}).get("prompt_tokens", 0) or 0) for entry in usage.values())
    completion = sum(
        int((entry or {}).get("completion_tokens", 0) or 0) for entry in usage.values()
    )
    return {"prompt_tokens": prompt, "completion_tokens": completion}


def _expert_section(expert_results: list[dict[str, Any]], *, per_expert: int = 3500) -> str:
    sections: list[str] = []
    for result in expert_results:
        if result.get("status") != "ok":
            continue
        sections.append(
            "\n".join(
                [
                    f"--- {result.get('id')} ({result.get('name')}), "
                    f"routing weight {result.get('weight', 0):.3f} ---",
                    f"confidence: {result.get('confidence', 0):.2f} — "
                    f"{result.get('confidence_reason') or 'no reason given'}",
                    f"answer:\n{_clip(str(result.get('answer') or ''), per_expert, label='expert answer')}",
                    "key_points: " + (" | ".join(result.get("key_points") or []) or "(none)"),
                    "assumptions: " + (" | ".join(result.get("assumptions") or []) or "(none)"),
                    "uncertainties: " + (" | ".join(result.get("uncertainties") or []) or "(none)"),
                ]
            )
        )
    return "\n\n".join(sections) or "(no usable expert answers)"


def _critic_section(critic: dict[str, Any] | None, *, limit: int = 6000) -> str:
    if not critic:
        return "Critic report:\n(no critic pass was run)"
    payload = {
        key: critic.get(key)
        for key in ("per_expert", "agreements", "conflicts", "gaps", "overall_risk")
        if key in critic
    }
    return "Critic report:\n" + _clip(
        json.dumps(payload, ensure_ascii=False, indent=2), limit, label="critic report"
    )


def build_synthesizer_prompt(
    user_query: str,
    expert_results: list[dict[str, Any]],
    critic: dict[str, Any] | None,
    *,
    memory_context: str = "",
    history_context: str = "",
    attachment_context: str = "",
) -> str:
    sections: list[str] = []
    if memory_context.strip():
        sections.append(f"Conversation memory:\n{memory_context.strip()}")
    if history_context.strip():
        sections.append(
            "Recent conversation (resolve references; do not repeat it verbatim):\n"
            f"{history_context.strip()}"
        )
    if attachment_context.strip():
        sections.append(
            f"Attached / selected content available to the experts:\n{attachment_context.strip()}"
        )
    per_expert = max(
        1200,
        min(
            int(MOE_EXPERT_OUTPUT_CHARS or 4000),
            max(1200, int(MOE_SYNTHESIS_INPUT_CHARS or 12000) // max(1, len(expert_results))),
        ),
    )
    return render_prompt(
        "synthesizer.md",
        query=user_query,
        context="\n\n".join(sections) or "(no extra context)",
        experts=_expert_section(expert_results, per_expert=per_expert),
        critic=_critic_section(critic),
    )


def _legacy_outputs(expert_results: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    outputs = []
    for result in expert_results:
        answer = str(result.get("answer") or "").strip()
        if result.get("status") != "ok" or not answer:
            answer = f"[Expert {result.get('id')} error: {result.get('error') or 'no answer'}]"
        outputs.append(
            {
                "agent_id": result.get("agent_id"),
                "label": result.get("name"),
                "task": query,
                "output": answer,
            }
        )
    return outputs


def _write_trace(root: Path | None, trace: dict[str, Any], *, enabled: bool) -> str:
    if root is None or not enabled:
        return ""
    try:
        trace_dir = Path(root) / ".palimind" / "moe_traces"
        trace_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        path = trace_dir / f"{stamp}-{trace.get('request_id', 'req')}.json"
        path.write_text(json.dumps(trace, ensure_ascii=False, indent=2), encoding="utf-8")
        # Bounded history: traces are diagnostics, not an unbounded log.
        files = sorted(trace_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[200:]:
            try:
                old.unlink()
            except OSError:
                pass
        return str(path.relative_to(Path(root)))
    except OSError:
        return ""


def _resolve_config(root: Path | None) -> dict[str, Any]:
    if root is None:
        return {}
    try:
        from palimind.config import load_config

        return load_config(root)
    except Exception:  # noqa: BLE001 - config must not sink the pipeline
        return {}


def _max_concurrency(num_experts: int, ollama_url: str, worker_model: str) -> int:
    from palimind.llm.mixture_of_expert.orchestrator import _max_concurrency as legacy_max

    return legacy_max(num_experts, ollama_url, worker_model)


async def _stream_synthesis(
    prompt: str,
    model: str,
    ollama_url: str,
    emit: Callable[[Event], Awaitable[None]],
    *,
    read_timeout: float,
) -> tuple[str, dict, bool, str]:
    from palimind.llm.mixture_of_expert.orchestrator import _stream_completion

    return await _stream_completion(prompt, model, ollama_url, emit, read_timeout=read_timeout)


async def _gather_briefing(
    query: str,
    *,
    ollama_url: str,
    model: str,
    root: Path | None,
    history: list[dict] | None,
    emit: Callable[[Event], Awaitable[None]],
) -> tuple[str, list[dict], float]:
    from palimind import settings

    await emit({"type": "planning", "text": "Gathering shared web briefing..."})
    await emit(
        {
            "type": "agent:tool_call",
            "agent_id": 0,
            "tool": "web_search",
            "args": {"query": query},
        }
    )
    started = time.monotonic()
    briefing = ""
    sources: list[dict] = []
    try:
        if settings.SEARCH_PIPELINE:
            from palimind.core.search_pipeline import run_search_pipeline

            bundle = await run_search_pipeline(
                query,
                ollama_url=ollama_url,
                model=model,
                depth=settings.SEARCH_DEPTH or "standard",
                root=root,
                history=history,
                on_event=emit,
                llm_fn=llm_chat_safe,
            )
            briefing = bundle.to_prompt()
            sources = [source.to_dict() for source in bundle.sources]
        else:
            from palimind.core.web_search import perform_web_search

            briefing = await asyncio.to_thread(
                perform_web_search, query, max_results=6, fetch_content=True
            )
            from palimind.generative.citation import parse_web_sources

            sources = [source.to_dict() for source in parse_web_sources(briefing)]
    except Exception as exc:  # noqa: BLE001 - briefing is best-effort
        print(f"[moe-v2] search pipeline failed: {exc}")
        try:
            from palimind.core.web_search import perform_web_search

            briefing = await asyncio.to_thread(
                perform_web_search, query, max_results=6, fetch_content=True
            )
        except Exception:
            briefing = ""
    await emit(
        {
            "type": "agent:tool_result",
            "agent_id": 0,
            "tool": "web_search",
            "result": sources or {"summary": "No live sources returned"},
        }
    )
    return briefing, sources, time.monotonic() - started


async def run_moe_pipeline_v2(
    user_query: str,
    ollama_url: str,
    orchestrator_model: str,
    worker_model: str,
    num_workers: int = 4,
    on_progress: Callable[[Event], Awaitable[None]] | None = None,
    short_term: list[dict] | None = None,
    mid_term_summary: str | None = None,
    long_term_episodes: list[dict] | None = None,
    root: Path | None = None,
    worker_url: str | None = None,
    force_web: bool = False,
    attachment_context: str = "",
    files_filter: list[str] | None = None,
    stream_synthesis: bool = False,
) -> dict[str, Any]:
    from palimind.llm.mixture_of_expert import orchestrator as legacy

    request_id = uuid.uuid4().hex[:12]
    started = time.monotonic()
    deadline = started + max(30.0, float(MOE_V2_TOTAL_TIMEOUT or 900.0))
    worker_url = worker_url or ollama_url

    def remaining() -> float:
        return max(0.0, deadline - time.monotonic())

    async def emit(event: Event) -> None:
        if on_progress is not None:
            await on_progress(event)

    cfg = _resolve_config(root)
    max_experts = max(1, min(int(cfg.get("moe_max_experts") or MOE_V2_MAX_EXPERTS or 4), 8))
    exploration = float(cfg.get("moe_router_exploration", MOE_V2_ROUTER_EXPLORATION) or 0.0)
    trace_enabled = bool(cfg.get("moe_trace", MOE_V2_TRACE))
    try:
        registry = load_expert_registry(root)
    except Exception as exc:  # noqa: BLE001 - registry failure has one safe answer
        message = (
            "I couldn't start the expert pipeline because its configuration is invalid: "
            f"{exc}. Please check the MoE expert config or switch to default chat."
        )
        await emit({"type": "complete"})
        return {
            "plan": [],
            "outputs": [],
            "expert_results": [],
            "synthesis": message,
            "synthesis_streamed": False,
            "route": {},
            "critic": None,
            "usage": {},
            "timings": {"total": time.monotonic() - started},
            "citations": None,
            "pipeline": "v2",
            "trace": {"request_id": request_id, "error": str(exc)},
        }
    max_experts = min(max_experts, max(1, len(registry.enabled())))

    try:
        from palimind.memory.hierarchical import format_hierarchical_memory_context

        memory_ctx = legacy._strip_process_details(
            format_hierarchical_memory_context(mid_term_summary, long_term_episodes or [])
        )
    except Exception:
        memory_ctx = ""
    history_context = legacy.format_chat_history(short_term, MOE_HISTORY_MAX_CHARS)
    attachment_context = legacy._clip_text(
        attachment_context, MOE_ATTACHMENT_MAX_CHARS, label="attachments"
    )
    if files_filter:
        selected = "\n".join(f"- {name}" for name in files_filter if str(name).strip())
        if selected:
            attachment_context = (
                f"{attachment_context}\n\n[SELECTED WORKSPACE FILES]\n{selected}"
            ).strip()

    light_model = ""
    if root is not None:
        light_model = cfg.get("light_model", "") or cfg.get("chat_model", "")
    light_url = worker_url
    if light_model:
        try:
            from palimind.opencode.router import resolve_model

            light_model, light_url, light_note = resolve_model(
                light_model, worker_url, fallback_model=worker_model
            )
            if light_note:
                print(f"[moe-v2] {light_note}")
        except Exception:
            light_url = worker_url

    collected_sources: list[dict] = []
    set_tool_context(
        root,
        worker_url,
        worker_model,
        light_model,
        source_collector=collected_sources,
    )

    usage: dict[str, dict] = {}
    timings: dict[str, float] = {}

    def _capture(stage: str, values: dict | None) -> None:
        if isinstance(values, dict) and values:
            usage[stage] = dict(values)

    # ── follow-up rewrite (shared with legacy) ───────────────────────────
    planning_query = user_query
    follow_up = bool(history_context) and legacy._looks_like_followup(user_query)
    if follow_up:
        await emit({"type": "planning", "text": "Using the conversation so far..."})
        started_rewrite = time.monotonic()
        planning_query = await asyncio.to_thread(
            legacy.rewrite_followup_query,
            user_query,
            history_context,
            light_model or orchestrator_model,
            light_url if light_model else ollama_url,
            lambda values: _capture("rewrite", values),
        )
        timings["rewrite"] = time.monotonic() - started_rewrite

    # ── route ────────────────────────────────────────────────────────────
    await emit({"type": "planning", "text": "Routing query..."})
    route_hints = legacy.heuristic_route(planning_query)
    route_hints["has_attachments"] = bool(attachment_context)
    if files_filter:
        route_hints["needs_docs"] = True
    if force_web:
        route_hints["needs_web"] = True
        route_hints["simple"] = False

    route_started = time.monotonic()
    decision: RouterDecision
    try:
        decision, router_usage = await asyncio.to_thread(
            route_request,
            planning_query,
            registry,
            ollama_url=light_url if light_model else ollama_url,
            model=light_model or orchestrator_model,
            history=history_context,
            route_hints=route_hints,
            max_experts=max_experts,
            use_cache=MOE_V2_ROUTER_CACHE,
            cache_ttl=MOE_V2_ROUTER_CACHE_TTL,
            repair_attempts=1,
            exploration_rate=exploration,
        )
        _capture("router", router_usage)
    except Exception as exc:  # noqa: BLE001 - routing must always fall back
        from palimind.llm.mixture_of_expert.router_v2 import fallback_decision

        decision = fallback_decision(planning_query, registry)
        decision.rationale = f"Router call failed ({exc}); used heuristic fallback."
    timings["route"] = time.monotonic() - route_started
    if force_web and "search" not in decision.needs_tools:
        decision.needs_tools.append("search")
    if force_web:
        decision.complexity = (
            "moderate" if decision.complexity == "trivial" else decision.complexity
        )
    if "search" in decision.needs_tools:
        route_hints["needs_web"] = True

    selected_ids = [expert_id for expert_id in decision.expert_ids if registry.get(expert_id)]
    if not selected_ids:
        selected_ids = [registry.default_expert().id]
    selected: list[tuple[ExpertDefinition, float]] = []
    weight_by_id = {
        str(entry.get("id")): float(entry.get("weight") or 0.0)
        for entry in decision.selected_experts
    }
    for expert_id in selected_ids[:max_experts]:
        expert = registry.get(expert_id)
        if expert is not None and expert.enabled:
            selected.append((expert, weight_by_id.get(expert_id, 1.0)))
    if not selected:
        selected = [(registry.default_expert(), 1.0)]

    await emit(
        {
            "type": "planning",
            "text": (
                f"Router: {decision.complexity} · "
                + ", ".join(expert.id for expert, _ in selected)
                + (" · critic" if decision.needs_critic else "")
            ),
        }
    )

    # Fast path: a trivial query goes to one expert, no critic, no synthesizer.
    fast_path = (
        MOE_V2_FAST_PATH
        and decision.complexity == "trivial"
        and len(selected) == 1
        and "search" not in decision.needs_tools
    )

    # ── shared search briefing ───────────────────────────────────────────
    briefing = ""
    briefing_sources: list[dict] = []
    if "search" in decision.needs_tools and not fast_path:
        briefing, briefing_sources, briefing_time = await _gather_briefing(
            planning_query,
            ollama_url=ollama_url,
            model=light_model or orchestrator_model,
            root=root,
            history=short_term,
            emit=emit,
        )
        timings["briefing"] = briefing_time

    plan = [
        {
            "agent_id": index,
            "label": expert.name,
            "task": planning_query,
            "tools": list(expert.tools),
            "context": "",
            "weight": weight,
        }
        for index, (expert, weight) in enumerate(selected, start=1)
    ]
    await emit(
        {
            "type": "moe_plan",
            "plan": [
                {
                    "id": f"moe-{index}",
                    "label": expert.name,
                    "task": _clip(planning_query, 300, label="task"),
                }
                for index, (expert, _) in enumerate(selected, start=1)
            ],
        }
    )

    # ── run experts in parallel and independently ────────────────────────
    loop = asyncio.get_running_loop()
    semaphore = asyncio.Semaphore(_max_concurrency(len(selected), worker_url, worker_model))

    async def run_one(index: int, expert: ExpertDefinition, weight: float) -> dict[str, Any]:
        agent_id = index
        await emit(
            {
                "type": "agent_start",
                "agent_id": agent_id,
                "label": expert.name,
                "task": _clip(planning_query, 80, label="task"),
            }
        )

        def on_step(text: str) -> None:
            asyncio.run_coroutine_threadsafe(
                emit({"type": "agent_step", "agent_id": agent_id, "text": text}), loop
            )

        def on_event(event_type: str, payload: dict) -> None:
            asyncio.run_coroutine_threadsafe(
                emit({"type": event_type, "agent_id": agent_id, **payload}), loop
            )

        expert_usage: dict[str, int] = {}

        def on_usage(values: dict) -> None:
            expert_usage.update(values or {})

        timeout = expert.timeout or MOE_AGENT_TIMEOUT or 420.0
        timeout = min(float(timeout), max(1.0, remaining()))
        try:
            async with semaphore:
                result = await run_expert_with_retries(
                    expert,
                    planning_query,
                    agent_id=agent_id,
                    worker_model=worker_model,
                    ollama_url=worker_url,
                    retries=MOE_V2_EXPERT_RETRIES,
                    timeout=timeout,
                    briefing=briefing,
                    history_context=history_context,
                    attachment_context=attachment_context,
                    on_step=on_step,
                    event_cb=on_event,
                )
        except Exception as exc:  # noqa: BLE001 - isolate one expert
            result = {
                "id": expert.id,
                "name": expert.name,
                "model": expert.model or worker_model,
                "status": "failed",
                "answer": "",
                "key_points": [],
                "assumptions": [],
                "uncertainties": [],
                "confidence": 0.0,
                "confidence_reason": str(exc),
                "error": str(exc) or exc.__class__.__name__,
                "latency": 0.0,
                "usage": expert_usage,
            }
        result["weight"] = weight
        result["agent_id"] = agent_id
        result["task"] = planning_query
        if result.get("usage"):
            usage[f"expert_{expert.id}"] = dict(result["usage"])
            total = _usage_sum(usage)
            await emit(
                {
                    "type": "moe_usage",
                    "prompt_tokens": total["prompt_tokens"],
                    "completion_tokens": total["completion_tokens"],
                }
            )
        if result.get("status") == "ok":
            await emit(
                {
                    "type": "agent:token",
                    "agent_id": agent_id,
                    "text": str(result.get("answer") or ""),
                }
            )
        await emit({"type": "agent_complete", "agent_id": agent_id, "label": expert.name})
        return result

    agents_started = time.monotonic()
    expert_results = list(
        await asyncio.gather(
            *(
                run_one(index, expert, weight)
                for index, (expert, weight) in enumerate(selected, start=1)
            )
        )
    )
    timings["agents"] = time.monotonic() - agents_started
    usable = [result for result in expert_results if result.get("status") == "ok"]

    # ── optional critic ──────────────────────────────────────────────────
    critic: dict[str, Any] | None = None
    if decision.needs_critic and usable and remaining() > 5:
        await emit({"type": "verifying", "text": "Checking expert answers..."})
        critic_started = time.monotonic()

        def critic_usage(values: dict) -> None:
            _capture("critic", values)

        critic = await asyncio.to_thread(
            run_critic,
            planning_query,
            usable,
            model=light_model or orchestrator_model,
            ollama_url=ollama_url,
            usage_cb=critic_usage,
        )
        timings["critic"] = time.monotonic() - critic_started
        await emit(
            {
                "type": "verifying",
                "text": (
                    f"Critic: risk {critic.get('overall_risk')} · "
                    f"{len(critic.get('conflicts') or [])} conflict(s)"
                ),
            }
        )

    # ── optional one-round debate ────────────────────────────────────────
    debated = False
    if (
        MOE_V2_DEBATE
        and decision.complexity == "complex"
        and critic is not None
        and critic_has_conflicts(critic)
        and remaining() > 10
        and _usage_tokens(usage) < max(1, int(MOE_V2_MAX_TOKENS or 0))
    ):
        await emit({"type": "verifying", "text": "Running one debate round..."})
        debate_started = time.monotonic()
        try:
            expert_results = await run_debate_round(
                planning_query,
                expert_results,
                critic,
                registry.experts,
                model=worker_model,
                ollama_url=worker_url,
                usage_cb=lambda values: _capture("debate", values),
                max_experts=max_experts,
            )
            debated = True
            usable = [result for result in expert_results if result.get("status") == "ok"]
        except Exception as exc:  # noqa: BLE001 - debate is optional
            print(f"[moe-v2] debate failed: {exc}")
        timings["debate"] = time.monotonic() - debate_started

    # ── synthesizer ──────────────────────────────────────────────────────
    direct_answer = False
    synthesis_streamed = False
    synthesis_prompt = ""
    synthesis = ""
    synthesize = bool(usable) and (
        len(usable) > 1
        or (critic is not None and critic_needs_refinement(critic))
        or decision.complexity != "trivial"
    )
    if not usable:
        synthesis = (
            "I couldn't complete this request — every selected expert failed or timed out. "
            "Please retry, or switch to the default chat mode."
        )
    elif fast_path or not synthesize:
        synthesis = str(usable[0].get("answer") or "").strip()
        direct_answer = True
    else:
        await emit({"type": "synthesizing", "text": "Synthesizing the answer..."})
        synthesis_started = time.monotonic()
        synthesis_prompt = build_synthesizer_prompt(
            planning_query,
            usable,
            critic,
            memory_context=memory_ctx,
            history_context=history_context,
            attachment_context=attachment_context,
        )
        if stream_synthesis and remaining() > 2:
            synthesis, stream_usage, streamed, stream_error = await _stream_synthesis(
                synthesis_prompt,
                orchestrator_model,
                ollama_url,
                emit,
                read_timeout=max(30.0, min(600.0, remaining())),
            )
            _capture("synthesis", stream_usage)
            synthesis_streamed = streamed
            if (stream_error or not synthesis.strip()) and remaining() > 2:
                if synthesis.strip():
                    print(f"[moe-v2] streaming synthesis interrupted: {stream_error}")
                retry = await asyncio.to_thread(
                    llm_chat_safe,
                    [{"role": "user", "content": synthesis_prompt}],
                    orchestrator_model,
                    ollama_url,
                    read_timeout=max(30.0, min(600.0, remaining())),
                    num_ctx=MOE_NUM_CTX,
                    error_prefix="[synthesis error",
                )
                retry_text = str(retry.get("content") or "").strip()
                if retry_text and not retry_text.startswith("[synthesis error"):
                    synthesis = retry_text
                    _capture("synthesis", retry.get("usage"))
        else:
            result = await asyncio.to_thread(
                llm_chat_safe,
                [{"role": "user", "content": synthesis_prompt}],
                orchestrator_model,
                ollama_url,
                read_timeout=max(30.0, min(600.0, remaining())),
                num_ctx=MOE_NUM_CTX,
                error_prefix="[synthesis error",
            )
            synthesis = str(result.get("content") or "").strip()
            _capture("synthesis", result.get("usage"))
        timings["synthesis"] = time.monotonic() - synthesis_started
        if not synthesis or synthesis.startswith("[synthesis error"):
            synthesis = str(usable[0].get("answer") or "").strip()
            direct_answer = True

    # ── citations (same best-effort pass as legacy) ──────────────────────
    citation_payload: dict | None = None
    try:
        from palimind.generative.citation import finalize_citations, parse_web_sources
        from palimind.research import dedupe_sources, score_sources, sources_from_collected

        raw_sources = (
            sources_from_collected(collected_sources)
            + list(briefing_sources)
            + parse_web_sources(briefing)
        )
        citation_sources = score_sources(dedupe_sources(raw_sources))
        if citation_sources and synthesis:
            result = finalize_citations(synthesis, citation_sources)
            synthesis = result.text
            citation_payload = result.to_dict()
    except Exception as exc:  # noqa: BLE001 - citations are best-effort
        print(f"[moe-v2] citation pass failed: {exc}")

    timings["total"] = time.monotonic() - started
    totals = _usage_sum(usage)
    trace = {
        "request_id": request_id,
        "pipeline": "v2",
        "created_at": time.time(),
        "query": planning_query,
        "router": decision.to_dict(),
        "experts": [
            {
                "id": result.get("id"),
                "name": result.get("name"),
                "model": result.get("model"),
                "status": result.get("status"),
                "weight": result.get("weight"),
                "latency": round(float(result.get("latency") or 0.0), 3),
                "confidence": result.get("confidence"),
                "tokens": result.get("usage") or {},
                "revised": bool(result.get("revised")),
            }
            for result in expert_results
        ],
        "critic": {
            "ran": critic is not None,
            "overall_risk": (critic or {}).get("overall_risk"),
            "conflicts": len((critic or {}).get("conflicts") or []),
            "gaps": len((critic or {}).get("gaps") or []),
            "fallback": bool((critic or {}).get("fallback")),
        },
        "debate": debated,
        "direct_answer": direct_answer,
        "synthesis_streamed": synthesis_streamed,
        "usage": usage,
        "usage_totals": totals,
        "timings": {key: round(value, 3) for key, value in timings.items()},
    }
    trace_path = _write_trace(root, trace, enabled=trace_enabled)
    if trace_path:
        trace["path"] = trace_path
    if root is not None:
        try:
            from palimind.llm.mixture_of_expert.router_v2 import save_router_health

            save_router_health(Path(root) / ".palimind" / "moe_router_health.json")
        except Exception:
            pass
    await emit({"type": "trace", "trace": trace})
    await emit({"type": "complete"})

    return {
        "plan": plan,
        "outputs": _legacy_outputs(expert_results, planning_query),
        "expert_results": expert_results,
        "synthesis": synthesis,
        "synthesis_streamed": synthesis_streamed,
        "route": decision.to_dict(),
        "critic": critic,
        "debate": debated,
        "direct_answer": direct_answer,
        "usage": usage,
        "timings": timings,
        "citations": citation_payload,
        "pipeline": "v2",
        "trace": trace,
    }
