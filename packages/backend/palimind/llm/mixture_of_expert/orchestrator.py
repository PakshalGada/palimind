from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from palimind.llm.mixture_of_expert.agents import run_agent
from palimind.llm.mixture_of_expert.llm import llm_chat_safe, llm_chat_stream
from palimind.llm.mixture_of_expert.planner import (
    _is_agent_failure,
    build_planner_prompt,
    build_synthesis_prompt,
    build_verify_prompt,
    normalize_plan,
    parse_plan,
)
from palimind.llm.mixture_of_expert.tools import set_tool_context
from palimind.opencode.client import proxy_auth_headers
from palimind.settings import (
    MOE_AGENT_TIMEOUT,
    MOE_ATTACHMENT_MAX_CHARS,
    MOE_HISTORY_MAX_CHARS,
    MOE_MAX_CONCURRENCY,
    MOE_NUM_CTX,
    MOE_VERIFY,
)

# ── query routing ─────────────────────────────────────────────────────────

_WEB_HINTS = re.compile(
    r"\b(latest|news|current|today|yesterday|breaking|price of|stock|weather|"
    r"who won|release|update|2024|2025|2026|recent|happened)\b",
    re.IGNORECASE,
)
_DOC_HINTS = re.compile(
    r"\b(my (documents?|docs?|files?|notes?|workspace|field)|the documents?|"
    r"in my (index|library)|which file)\b",
    re.IGNORECASE,
)
_CODE_HINTS = re.compile(
    r"\b(code|script|function|debug|python|implement|program|regex|algorithm|"
    r"refactor|write a (class|module|cli))\b",
    re.IGNORECASE,
)
_SIMPLE_HINTS = re.compile(
    r"^(hi|hello|hey|thanks|thank you|ok|okay|great|cool)[\s!.?]*$", re.IGNORECASE
)
_ATTACHMENT_HINTS = re.compile(
    r"\b(attached|attachment|uploaded|this (file|document|pdf|spreadsheet)|"
    r"the (file|document|pdf|spreadsheet) I (attached|uploaded))\b",
    re.IGNORECASE,
)
_PROCESS_DETAILS_RE = re.compile(
    r'\n?<details class="moe-process-details">.*?</details>\n?', re.DOTALL
)
_FOLLOWUP_START_RE = re.compile(
    r"^(and|but|so|then|also|what about|how about|why|how so|can you|could you|"
    r"please|continue|keep going|go on|expand|elaborate|more|tell me more|"
    r"the (first|second|third|last|other|same)|it|that|this|those|these)\b",
    re.IGNORECASE,
)
_FOLLOWUP_REFERENCE_RE = re.compile(
    r"\b(previous|above|earlier|last (answer|response|message)|your answer|"
    r"the (first|second|third|last) (one|option|point|item)|that list|this list)\b",
    re.IGNORECASE,
)
_SHORT_FOLLOWUP_RE = re.compile(
    r"^(why|how|and|so|then|more|continue|keep going|go on|really|elaborate|expand)\b",
    re.IGNORECASE,
)


def _moe_pipeline_mode(root: Path | None) -> str:
    """Choose the MoE pipeline implementation for this workspace.

    Priority: explicit env override -> workspace config -> legacy. Tests and
    direct callers that do not pass a workspace stay on the legacy path, which
    keeps the historical entry point stable; real workspaces get v2 because
    ``config.DEFAULTS`` sets ``moe_pipeline: "v2"``.
    """
    env = (os.environ.get("PALIMIND_MOE_PIPELINE") or "").strip().lower()
    if env in ("v2", "legacy"):
        return env
    if root is not None:
        try:
            from palimind.config import load_config

            value = str(load_config(root).get("moe_pipeline") or "").strip().lower()
            if value in ("v2", "legacy"):
                return value
        except Exception:  # noqa: BLE001 - malformed config must not break chat
            pass
    return "legacy"


def _clip_text(text: str, limit: int, *, label: str = "content") -> str:
    """Keep the useful head and tail of a prompt section under *limit* chars."""
    value = str(text or "").strip()
    if limit <= 0 or len(value) <= limit:
        return value
    marker = f"\n\n… [{len(value) - limit} characters of {label} elided] …\n\n"
    budget = max(0, limit - len(marker))
    head = int(budget * 0.7)
    tail = max(0, budget - head)
    return f"{value[:head]}{marker}{value[-tail:] if tail else ''}"


def _strip_process_details(text: str) -> str:
    """Remove the saved "View Agent Process" block from prior assistant turns."""
    return _PROCESS_DETAILS_RE.sub("\n", str(text or "")).strip()


def format_chat_history(
    short_term: list[dict] | None,
    max_chars: int = MOE_HISTORY_MAX_CHARS,
) -> str:
    """Format recent chat turns for MoE prompts without the saved process block.

    The session stores the full assistant answer (including the collapsible
    agent-process details) as message content. Feeding that back verbatim
    wastes context and lets stale tool logs leak into new plans, so strip it
    and keep a bounded transcript with the most recent turns last.
    """
    if not short_term:
        return ""
    lines: list[str] = []
    for message in short_term[-10:]:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "")
        if role not in ("user", "assistant", "system"):
            continue
        content = _strip_process_details(str(message.get("content") or ""))
        if not content:
            continue
        speaker = "User" if role == "user" else "Assistant"
        per_message = 1200 if role == "user" else 2400
        lines.append(f"{speaker}: {_clip_text(content, per_message, label='message')}")

    while len(lines) > 1 and sum(len(line) + 2 for line in lines) > max_chars:
        lines.pop(0)
    return _clip_text("\n\n".join(lines), max_chars, label="conversation history")


def _looks_like_followup(query: str) -> bool:
    value = (query or "").strip()
    if not value or _SIMPLE_HINTS.match(value):
        return False
    if _FOLLOWUP_START_RE.match(value) or _FOLLOWUP_REFERENCE_RE.search(value):
        return True
    # Very short messages ("Why?", "And the cost?") depend on the previous
    # turn; a short standalone question ("What is MoE?") does not.
    if len(value.split()) <= 4 and _SHORT_FOLLOWUP_RE.match(value):
        return True
    return False


def rewrite_followup_query(
    query: str,
    history_context: str,
    router_model: str,
    ollama_url: str,
    usage_cb: Callable[[dict], None] | None = None,
) -> str:
    """Turn a context-dependent follow-up into a standalone planning query."""
    if not history_context.strip():
        return query
    prompt = (
        "Rewrite the user's latest message as a standalone question or task for a "
        "planning system. Resolve pronouns and references such as 'the second one' "
        "using the conversation history. Preserve the user's intent. Return ONLY the "
        "rewritten message, in under 60 words, with no quotes or explanation.\n\n"
        f"Conversation history:\n{history_context}\n\n"
        f"Latest user message: {query}"
    )
    result = llm_chat_safe(
        [{"role": "user", "content": prompt}],
        router_model,
        ollama_url,
        temperature=0.0,
        num_predict=90,
        read_timeout=30.0,
        num_ctx=MOE_NUM_CTX,
        error_prefix="[rewrite error",
    )
    if usage_cb is not None:
        usage_cb(result.get("usage") or {})
    text = str(result.get("content") or "").strip()
    if not text or text.startswith("[rewrite error"):
        return query
    text = re.sub(
        r"^(rewritten( query| message)?|standalone( query)?)\s*:\s*", "", text, flags=re.I
    )
    text = text.strip().strip('"').strip("'").strip()
    if not text or len(text) > 500:
        return query
    return text


def _usage_totals(usage: dict[str, dict]) -> dict[str, int]:
    prompt = sum(int((entry or {}).get("prompt_tokens", 0) or 0) for entry in usage.values())
    completion = sum(
        int((entry or {}).get("completion_tokens", 0) or 0) for entry in usage.values()
    )
    return {"prompt_tokens": prompt, "completion_tokens": completion}


def heuristic_route(query: str) -> dict[str, Any]:
    """Fast keyword-based routing used as fallback / prior for the LLM router."""
    return {
        "needs_web": bool(_WEB_HINTS.search(query)),
        "needs_docs": bool(_DOC_HINTS.search(query)),
        "needs_code": bool(_CODE_HINTS.search(query)),
        "needs_memory": False,
        "simple": bool(_SIMPLE_HINTS.match(query.strip())),
    }


def route_query(
    query: str,
    router_model: str,
    ollama_url: str,
    usage_cb: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    """Classify the query to guide planning. LLM-based with heuristic fallback."""
    prior = heuristic_route(query)
    prompt = (
        "Classify this user query for an AI agent system. Respond with ONLY a JSON "
        "object with these boolean fields: needs_web (live/current internet info "
        "required), needs_docs (about the user's own indexed documents), needs_code "
        "(coding/execution required), needs_memory (past conversations referenced), "
        'simple (casual/trivial query).\n\nQuery: "' + query.replace('"', "'") + '"'
    )
    result = llm_chat_safe(
        [{"role": "user", "content": prompt}],
        router_model,
        ollama_url,
        format="json",
        temperature=0.0,
        num_predict=80,
        read_timeout=30.0,
        num_ctx=MOE_NUM_CTX,
        error_prefix="[router error",
    )
    if usage_cb is not None:
        usage_cb(result.get("usage") or {})
    try:
        parsed = json.loads(result["content"])
    except (json.JSONDecodeError, TypeError):
        return prior
    if not isinstance(parsed, dict):
        return prior

    route = dict(prior)
    for key in route:
        if key in parsed:
            route[key] = bool(parsed[key])
    return route


def _is_trivial_query(query: str) -> bool:
    """High-confidence triviality check that skips the router LLM entirely.

    Greetings, and short queries with no web/docs/code hints, are almost
    always general-knowledge questions answerable by a single direct
    response — running the full multi-agent pipeline on them wastes minutes.
    """
    q = query.strip()
    if not q:
        return True
    if _SIMPLE_HINTS.match(q):
        return True
    if len(q) <= 60 and not (
        _WEB_HINTS.search(q)
        or _DOC_HINTS.search(q)
        or _CODE_HINTS.search(q)
        or _ATTACHMENT_HINTS.search(q)
    ):
        return True
    return False


def _is_simple_route(route: dict[str, Any]) -> bool:
    """True when the query can take the single-agent direct path.

    A route flagged simple that ALSO needs web/docs/code/memory is treated
    as non-simple — the tools matter more than the simplicity.
    """
    if not route.get("simple"):
        return False
    return not any(route.get(k) for k in ("needs_web", "needs_docs", "needs_code", "needs_memory"))


def _agent_count_for_route(route: dict[str, Any], requested: int) -> int:
    if _is_simple_route(route):
        return 1
    if route.get("simple"):
        return max(1, min(requested, 2))
    return requested


def _default_plan(query: str, route: dict[str, Any], num_workers: int) -> list[dict[str, Any]]:
    """Fallback plan when the orchestrator LLM fails to produce valid JSON."""
    plan: list[dict[str, Any]] = []
    if route.get("needs_web"):
        plan.append(
            {
                "agent_id": 1,
                "label": "Researcher (Web Search)",
                "task": f"Search the web for up-to-date information and facts about: {query}",
                "tools": ["web_search", "fetch_url"],
                "context": query,
            }
        )
    plan.append(
        {
            "agent_id": len(plan) + 1,
            "label": "Analyst",
            "task": f"Analyze context and requirements for: {query}",
            "tools": ["document_search"] if route.get("needs_docs") else [],
            "context": query,
        }
    )
    if len(plan) < num_workers and route.get("needs_code"):
        plan.append(
            {
                "agent_id": len(plan) + 1,
                "label": "Engineer",
                "task": f"Formulate solution or code logic for: {query}",
                "tools": ["run_python", "write_file"],
                "context": query,
            }
        )
    return plan[:num_workers]


def _ensure_plan_capability(
    plan: list[dict[str, Any]],
    num_workers: int,
    tool_names: list[str],
    label: str,
    task: str,
    context: str,
) -> list[dict[str, Any]]:
    """Guarantee a tool-backed expert without dropping another required aspect.

    The planner is given routing hints, but a lazy/invalid plan can still miss
    web, document or code coverage. Add an expert when there is room; when the
    plan is full, fold the tools into the last expert instead of replacing it
    (replacing would silently drop another aspect the user asked for).
    """
    wanted = set(tool_names)
    if any(wanted & set(agent.get("tools", [])) for agent in plan):
        return plan
    if len(plan) < num_workers:
        plan.append(
            {
                "agent_id": len(plan) + 1,
                "label": label,
                "task": task,
                "tools": list(tool_names),
                "context": context,
            }
        )
        return plan
    if not plan:
        return plan
    last = plan[-1]
    last["tools"] = list(dict.fromkeys([*last.get("tools", []), *tool_names]))
    last["task"] = f"{last.get('task', '')}\nAlso handle: {task}".strip()
    return plan


def _with_tag(model: str) -> str:
    """Normalize an Ollama model name: ``qwen3`` and ``qwen3:latest`` are the same."""
    model = model.strip()
    return model if ":" in model.rsplit("/", 1)[-1] else f"{model}:latest"


def _model_is_loaded(ollama_url: str, model: str) -> bool:
    """Return True when *model* is currently resident in Ollama (/api/ps)."""
    import httpx

    try:
        resp = httpx.get(
            f"{ollama_url.rstrip('/')}/api/ps", timeout=5.0, headers=proxy_auth_headers(ollama_url)
        )
        if resp.status_code != 200:
            return False
        data = resp.json()
        want = _with_tag(model)
        return any(
            _with_tag(str(m.get("model") or m.get("name") or "")) == want
            for m in data.get("models", [])
        )
    except Exception:
        return False


def _max_concurrency(num_workers: int, ollama_url: str = "", worker_model: str = "") -> int:
    """Clamp parallel agent execution.

    Precedence:
    1. Explicit PALIMIND_MOE_MAX_CONCURRENCY override.
    2. If all workers share the same model that is already loaded in Ollama,
       cap at 2 — concurrent requests on one model just queue, but a second
       slot lets one agent's slow tool I/O overlap another's LLM call.
    3. Fall back to a system-RAM heuristic.
    """
    configured = MOE_MAX_CONCURRENCY
    if configured > 0:
        return max(1, min(configured, num_workers))
    if ollama_url and worker_model and _model_is_loaded(ollama_url, worker_model):
        return max(1, min(2, num_workers))
    try:
        import psutil

        ram_gb = psutil.virtual_memory().total / (1024**3)
        if ram_gb < 8:
            return 1
        if ram_gb < 16:
            return 2
    except Exception:
        pass
    return min(num_workers, 4)


def _needs_refinement(critique: dict[str, Any]) -> bool:
    if not critique or not isinstance(critique, dict):
        return False
    if critique.get("answers_query") is False:
        return True
    for key in ("missing_scope", "missing_facts", "conflicts", "unsupported_citations"):
        if str(critique.get(key) or "").strip():
            return True
    return False


def _format_verify_feedback(critique: dict[str, Any]) -> str:
    lines = []
    for key, label in (
        ("missing_scope", "Did not fully answer the query"),
        ("missing_facts", "Missing important facts"),
        ("conflicts", "Conflicting or unsupported claims"),
        ("unsupported_citations", "Citations not supported by the expert outputs"),
        ("suggestions", "Suggestions"),
    ):
        value = str(critique.get(key) or "").strip()
        if value:
            lines.append(f"- {label}: {value}")
    return (
        "\n".join(lines)
        if lines
        else "Reviewer found no specific issues; make the answer more precise."
    )


# ── pipeline ──────────────────────────────────────────────────────────────


async def _stream_completion(
    prompt: str,
    model: str,
    ollama_url: str,
    emit: Callable[[dict], Awaitable[None]],
    *,
    read_timeout: float = 600.0,
) -> tuple[str, dict, bool, str]:
    """Stream a synthesis call and forward tokens as ``synthesis_token`` events.

    Returns ``(content, usage, streamed, error)``. The worker thread owns the
    blocking HTTP stream; tokens are put on an asyncio queue so the event loop
    can keep flushing SSE progress while the model writes.
    """
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def worker() -> None:
        parts: list[str] = []
        fallback_content = ""
        usage: dict = {}
        error = ""
        try:
            for event in llm_chat_stream(
                [{"role": "user", "content": prompt}],
                model,
                ollama_url,
                read_timeout=read_timeout,
                num_ctx=MOE_NUM_CTX,
            ):
                if event.get("type") == "token":
                    text = str(event.get("text") or "")
                    if text:
                        parts.append(text)
                        try:
                            loop.call_soon_threadsafe(queue.put_nowait, ("token", text))
                        except RuntimeError:  # event loop already closed
                            pass
                elif event.get("type") == "usage":
                    usage = event.get("usage") or {}
                if event.get("type") in ("tool_calls", "usage"):
                    # Some OpenAI-compatible endpoints send the whole content
                    # in the final event instead of token deltas.
                    fallback_content = str(event.get("content") or fallback_content)
        except Exception as exc:  # noqa: BLE001 - caller falls back / keeps partial
            error = str(exc)
        finally:
            final_content = "".join(parts) or fallback_content
            try:
                loop.call_soon_threadsafe(queue.put_nowait, ("done", final_content, usage, error))
            except RuntimeError:
                pass

    future = loop.run_in_executor(None, worker)
    streamed = False
    content = ""
    usage: dict = {}
    error = ""
    while True:
        item = await queue.get()
        if item[0] == "token":
            streamed = True
            await emit({"type": "synthesis_token", "text": item[1]})
            continue
        content, usage, error = str(item[1] or ""), item[2] or {}, str(item[3] or "")
        break
    await future
    return content, usage, streamed, error


async def run_moe_pipeline(
    user_query: str,
    ollama_url: str,
    orchestrator_model: str,
    worker_model: str,
    num_workers: int = 4,
    on_progress: Callable[[dict], Awaitable[None]] | None = None,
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
    if _moe_pipeline_mode(root) == "v2":
        from palimind.llm.mixture_of_expert.pipeline_v2 import run_moe_pipeline_v2

        return await run_moe_pipeline_v2(
            user_query=user_query,
            ollama_url=ollama_url,
            orchestrator_model=orchestrator_model,
            worker_model=worker_model,
            num_workers=num_workers,
            on_progress=on_progress,
            short_term=short_term,
            mid_term_summary=mid_term_summary,
            long_term_episodes=long_term_episodes,
            root=root,
            worker_url=worker_url,
            force_web=force_web,
            attachment_context=attachment_context,
            files_filter=files_filter,
            stream_synthesis=stream_synthesis,
        )

    from palimind.memory.hierarchical import format_hierarchical_memory_context

    memory_ctx = _strip_process_details(
        format_hierarchical_memory_context(mid_term_summary, long_term_episodes or [])
    )
    history_context = format_chat_history(short_term)
    attachment_context = _clip_text(
        attachment_context, MOE_ATTACHMENT_MAX_CHARS, label="attachments"
    )
    if files_filter:
        selected = "\n".join(f"- {name}" for name in files_filter if str(name).strip())
        if selected:
            attachment_context = (
                f"{attachment_context}\n\n[SELECTED WORKSPACE FILES]\n{selected}"
            ).strip()

    async def emit(event: dict):
        if on_progress:
            await on_progress(event)

    # Expose workspace context to agent tools (sandboxed file/doc/memory access).
    # Every web source the expert agents discover is collected so the final
    # synthesis can carry a real bibliography and inline citations.
    collected_sources: list[dict] = []
    light_model = ""
    if root is not None:
        try:
            from palimind.config import load_config

            cfg = load_config(root)
            light_model = cfg.get("light_model", "") or cfg.get("chat_model", "")
        except Exception:
            light_model = ""
    # The light model backs query routing and document/entity extraction. Resolve
    # it to something installed so a stale config value can't 404 those helpers
    # (the main plan/agent/synthesis models are resolved by the API server).
    light_url = worker_url or ollama_url
    if light_model:
        from palimind.opencode.router import resolve_model

        light_model, light_url, light_note = resolve_model(
            light_model, worker_url or ollama_url, fallback_model=worker_model
        )
        if light_note:
            print(f"[moe] {light_note}")
    set_tool_context(
        root,
        worker_url or ollama_url,
        worker_model,
        light_model,
        source_collector=collected_sources,
    )

    # ── usage telemetry / stage timings ──────────────────────────────────
    usage: dict[str, dict] = {}
    timings: dict[str, float] = {}
    t_start = time.monotonic()

    def _capture(stage: str, result: dict) -> None:
        u = result.get("usage") or {}
        if u:
            usage[stage] = u

    # ── Route ────────────────────────────────────────────────────────────
    planning_query = user_query
    follow_up = bool(history_context) and _looks_like_followup(user_query)
    if follow_up:
        await emit({"type": "planning", "text": "Using the conversation so far..."})
        t = time.monotonic()
        planning_query = await asyncio.to_thread(
            rewrite_followup_query,
            user_query,
            history_context,
            light_model or orchestrator_model,
            light_url if light_model else ollama_url,
            lambda u: _capture("rewrite", {"usage": u}),
        )
        timings["rewrite"] = time.monotonic() - t

    await emit({"type": "planning", "text": "Routing query..."})
    t = time.monotonic()
    if _is_trivial_query(planning_query) and not follow_up:
        # High-confidence trivial query: skip the router LLM call entirely.
        route = heuristic_route(planning_query)
        route["simple"] = True
    else:
        route = await asyncio.to_thread(
            route_query,
            planning_query,
            light_model or orchestrator_model,  # classification → cheap model
            light_url if light_model else ollama_url,
            lambda u: _capture("route", {"usage": u}),
        )
    timings["route"] = time.monotonic() - t

    # Keep the full chat turn's context visible to the planner and experts.
    route["has_attachments"] = bool(attachment_context)
    if files_filter:
        # Explicitly selected workspace files are a document-search request.
        route["needs_docs"] = True

    # The user explicitly enabled web search for this turn: never take the
    # tool-less direct path, and always gather live sources.
    if force_web:
        route["needs_web"] = True
        route["simple"] = False

    num_workers = _agent_count_for_route(route, num_workers)
    simple_route = _is_simple_route(route)

    # ── Shared web briefing (decomposed search, injected into every agent) ──
    briefing = ""
    if route.get("needs_web"):
        await emit({"type": "planning", "text": "Gathering shared web briefing..."})
        await emit(
            {
                "type": "agent:tool_call",
                "agent_id": 0,
                "tool": "web_search",
                "args": {"query": planning_query},
            }
        )
        t = time.monotonic()
        briefing_sources: list[dict] = []
        try:
            from palimind import settings
            from palimind.core.search_pipeline import run_search_pipeline

            if settings.SEARCH_PIPELINE:
                bundle = await run_search_pipeline(
                    planning_query,
                    ollama_url=ollama_url,
                    model=light_model or orchestrator_model,
                    depth=settings.SEARCH_DEPTH or "standard",
                    root=root,
                    history=short_term,
                    on_event=emit,
                    llm_fn=llm_chat_safe,
                )
                briefing = bundle.to_prompt()
                briefing_sources = [source.to_dict() for source in bundle.sources]
            else:
                from palimind.core.web_search import perform_web_search

                briefing = await asyncio.to_thread(
                    perform_web_search, planning_query, max_results=6, fetch_content=True
                )
                try:
                    from palimind.generative.citation import parse_web_sources

                    briefing_sources = [source.to_dict() for source in parse_web_sources(briefing)]
                except Exception:
                    briefing_sources = []
        except Exception as exc:  # noqa: BLE001 - briefing must never sink the run
            print(f"[moe] search pipeline failed: {exc}")
            try:
                from palimind.core.web_search import perform_web_search

                briefing = await asyncio.to_thread(
                    perform_web_search, planning_query, max_results=6, fetch_content=True
                )
            except Exception:
                briefing = ""
        timings["briefing"] = time.monotonic() - t
        await emit(
            {
                "type": "agent:tool_result",
                "agent_id": 0,
                "tool": "web_search",
                "result": briefing_sources or {"summary": "No live sources returned"},
            }
        )

    # ── Plan ─────────────────────────────────────────────────────────────
    if simple_route:
        # Fast path: a simple general-knowledge question gets ONE direct
        # responder with no tools — no planner LLM call, no multi-agent.
        await emit({"type": "planning", "text": "Simple query — direct response path..."})
        plan: list[dict[str, Any]] = [
            {
                "agent_id": 1,
                "label": "Direct Responder",
                "task": f"Answer the user's question directly and concisely: {planning_query}",
                "tools": [],
                "context": "",
            }
        ]
    else:
        await emit({"type": "planning", "text": "Planning with orchestrator model..."})
        t = time.monotonic()
        plan_prompt = build_planner_prompt(
            planning_query,
            num_workers,
            memory_context=memory_ctx,
            route_hints=route,
            history_context=history_context,
            attachment_context=attachment_context,
        )
        plan_result = await asyncio.to_thread(
            llm_chat_safe,
            [{"role": "user", "content": plan_prompt}],
            orchestrator_model,
            ollama_url,
            format="json",
            temperature=0.2,
            read_timeout=600.0,
            num_ctx=MOE_NUM_CTX,
            error_prefix="[orchestrator error",
        )
        _capture("planner", plan_result)
        timings["plan"] = time.monotonic() - t
        plan = parse_plan(plan_result["content"], num_workers)

        if not plan:
            plan = _default_plan(planning_query, route, num_workers)

        # Apply routing hints: guarantee the required capabilities exist.
        if route.get("needs_web"):
            plan = _ensure_plan_capability(
                plan,
                num_workers,
                ["web_search", "fetch_url"],
                "Researcher (Web Search)",
                (f"Search the web for up-to-date information and facts about: {planning_query}"),
                planning_query,
            )
        if route.get("needs_docs"):
            plan = _ensure_plan_capability(
                plan,
                num_workers,
                ["document_search"],
                "Document Analyst",
                (
                    "Search the user's indexed workspace documents and extract "
                    f"the facts needed for: {planning_query}"
                ),
                planning_query,
            )
        if route.get("needs_code"):
            plan = _ensure_plan_capability(
                plan,
                num_workers,
                ["run_python", "write_file"],
                "Engineer",
                f"Implement and verify the code needed for: {planning_query}",
                planning_query,
            )
        # Re-validate after hint injection: cap the count, filter tools and
        # drop any duplicated task.
        plan = normalize_plan(plan, num_workers)
        if not plan:
            plan = _default_plan(planning_query, route, num_workers)

    # Surface the finalized plan so the activity surface can show the expert
    # lanes (and their status) from the first moment, not only once they start.
    await emit(
        {
            "type": "moe_plan",
            "plan": [
                {
                    "id": f"moe-{agent.get('agent_id', index + 1)}",
                    "label": agent.get("label") or f"Expert {index + 1}",
                    "task": agent.get("task", ""),
                }
                for index, agent in enumerate(plan[:num_workers])
            ],
        }
    )

    # ── Execute agents (concurrency-limited) ─────────────────────────────
    loop = asyncio.get_running_loop()
    semaphore = asyncio.Semaphore(
        _max_concurrency(num_workers, worker_url or ollama_url, worker_model)
    )

    async def run_single_agent(sub_task: dict, idx: int) -> dict:
        agent_id = sub_task.get("agent_id", idx + 1)
        label = sub_task.get("label") or f"Agent {agent_id}"
        task_desc = sub_task.get("task", "")[:80]

        await emit(
            {
                "type": "agent_start",
                "agent_id": agent_id,
                "label": label,
                "task": task_desc,
            }
        )

        def on_step_callback(step_text: str):
            if stopped[0]:
                return
            asyncio.run_coroutine_threadsafe(
                emit(
                    {
                        "type": "agent_step",
                        "agent_id": agent_id,
                        "text": step_text,
                    }
                ),
                loop,
            )

        def on_agent_event(etype: str, payload: dict):
            # Stream every expert tool call/result and thought live. The event
            # callback runs in a worker thread, so hop back to the event loop.
            if stopped[0]:
                return
            asyncio.run_coroutine_threadsafe(
                emit({"type": etype, "agent_id": agent_id, **payload}),
                loop,
            )

        agent_usage: dict[str, int] = {}
        stopped = [False]

        try:
            async with semaphore:
                agent_call = asyncio.to_thread(
                    run_agent,
                    agent_id,
                    sub_task,
                    worker_model,
                    worker_url or ollama_url,
                    None,  # adaptive per-agent budget
                    on_step_callback,
                    briefing=briefing,
                    history_context=history_context,
                    attachment_context=attachment_context,
                    usage_cb=agent_usage.update,
                    event_cb=on_agent_event,
                    token_stream=True,
                )
                if MOE_AGENT_TIMEOUT and MOE_AGENT_TIMEOUT > 0:
                    output = await asyncio.wait_for(agent_call, timeout=MOE_AGENT_TIMEOUT)
                else:
                    output = await agent_call
        except TimeoutError:
            stopped[0] = True
            output = f"[Agent {agent_id} timed out after {MOE_AGENT_TIMEOUT:.0f}s]"
        except Exception as e:  # noqa: BLE001 - one failing worker must not sink the run
            output = f"[Agent {agent_id} error: {e}]"
        if agent_usage:
            usage[f"agent_{agent_id}"] = dict(agent_usage)
            await emit({"type": "moe_usage", **_usage_totals(usage)})

        await emit(
            {
                "type": "agent_complete",
                "agent_id": agent_id,
                "label": label,
            }
        )
        return {
            "agent_id": agent_id,
            "label": label,
            "task": sub_task.get("task", ""),
            "output": output,
        }

    tasks = [run_single_agent(sub_task, i) for i, sub_task in enumerate(plan[:num_workers])]
    t = time.monotonic()
    agent_outputs = list(await asyncio.gather(*tasks))
    timings["agents"] = time.monotonic() - t

    # ── Synthesize ───────────────────────────────────────────────────────
    usable_outputs = [ao for ao in agent_outputs if not _is_agent_failure(ao.get("output", ""))]
    # Direct path: a single expert already answered the query — re-running the
    # whole synthesis (and verification) through another LLM call is pure
    # latency. A failed lone expert falls through to the error path below.
    direct_answer = len(agent_outputs) == 1 and bool(usable_outputs)
    synthesis_streamed = False
    synthesis_prompt = ""
    if direct_answer:
        synthesis = str(agent_outputs[0].get("output") or "").strip()
    elif not usable_outputs:
        synthesis = (
            "I couldn't complete this request — every expert agent failed or timed out. "
            "Please retry, or switch to the default chat mode."
        )
    else:
        await emit({"type": "synthesizing", "text": "Synthesizing results..."})
        t = time.monotonic()
        synthesis_prompt = build_synthesis_prompt(
            user_query,
            agent_outputs,
            memory_context=memory_ctx,
            history_context=history_context,
            attachment_context=attachment_context,
        )
        if stream_synthesis:
            synthesis, stream_usage, streamed, stream_error = await _stream_completion(
                synthesis_prompt, orchestrator_model, ollama_url, emit
            )
            if stream_usage:
                _capture("synthesis", {"usage": stream_usage})
            if stream_error and synthesis.strip():
                # A mid-stream failure can leave a truncated answer. Retry once
                # without streaming and replace the visible draft.
                print(f"[moe] streaming synthesis interrupted, retrying: {stream_error}")
                retry_result = await asyncio.to_thread(
                    llm_chat_safe,
                    [{"role": "user", "content": synthesis_prompt}],
                    orchestrator_model,
                    ollama_url,
                    read_timeout=600.0,
                    num_ctx=MOE_NUM_CTX,
                    error_prefix="[synthesis error",
                )
                retry_content = str(retry_result.get("content") or "").strip()
                if retry_content and not retry_content.startswith("[synthesis error"):
                    synthesis = retry_content
                    _capture("synthesis", retry_result)
                synthesis_streamed = streamed
            elif synthesis.strip():
                synthesis_streamed = streamed
            else:
                if stream_error:
                    print(f"[moe] streaming synthesis failed, retrying: {stream_error}")
                synthesis_result = await asyncio.to_thread(
                    llm_chat_safe,
                    [{"role": "user", "content": synthesis_prompt}],
                    orchestrator_model,
                    ollama_url,
                    read_timeout=600.0,
                    num_ctx=MOE_NUM_CTX,
                    error_prefix="[synthesis error",
                )
                _capture("synthesis", synthesis_result)
                synthesis = synthesis_result["content"]
        else:
            synthesis_result = await asyncio.to_thread(
                llm_chat_safe,
                [{"role": "user", "content": synthesis_prompt}],
                orchestrator_model,
                ollama_url,
                read_timeout=600.0,
                num_ctx=MOE_NUM_CTX,
                error_prefix="[synthesis error",
            )
            _capture("synthesis", synthesis_result)
            synthesis = synthesis_result["content"]
        timings["synthesis"] = time.monotonic() - t
        if usage:
            await emit({"type": "moe_usage", **_usage_totals(usage)})

    # ── Verify / refine (one bounded re-synthesis pass) ──────────────────
    if (
        MOE_VERIFY
        and synthesis
        and usable_outputs
        and not direct_answer
        and not synthesis.startswith("[synthesis error")
    ):
        await emit({"type": "verifying", "text": "Verifying synthesis quality..."})
        verify_model = light_model or orchestrator_model
        verify_prompt = build_verify_prompt(
            user_query, synthesis, usable_outputs, history_context=history_context
        )
        t = time.monotonic()
        verify_result = await asyncio.to_thread(
            llm_chat_safe,
            [{"role": "user", "content": verify_prompt}],
            verify_model,
            ollama_url,
            format="json",
            temperature=0.0,
            num_predict=400,
            read_timeout=60.0,
            num_ctx=MOE_NUM_CTX,
            error_prefix="[verify error",
        )
        _capture("verify", verify_result)
        timings["verify"] = time.monotonic() - t
        try:
            critique = json.loads(verify_result["content"])
        except (json.JSONDecodeError, TypeError):
            critique = {}
        if _needs_refinement(critique):
            feedback = _format_verify_feedback(critique)
            await emit({"type": "verifying", "text": "Refining synthesis after review..."})
            refined_prompt = (
                f"{synthesis_prompt}\n\nREVIEW FEEDBACK (address these issues and "
                f"return the improved final answer):\n{feedback}"
            )
            if stream_synthesis:
                # Replace the visible draft before streaming the improved one.
                await emit({"type": "synthesis_reset"})
                synthesis_streamed = True
                refined, refine_usage, _refined_streamed, refine_error = await _stream_completion(
                    refined_prompt, orchestrator_model, ollama_url, emit
                )
                if refine_usage:
                    _capture("synthesis_refine", {"usage": refine_usage})
                if refine_error:
                    # A partial refined draft is worse than a clean retry; use
                    # the non-streaming path so the final answer is complete.
                    print(f"[moe] streaming refine failed, retrying: {refine_error}")
                    refined = ""
                refined = refined.strip()
                if not refined:
                    if refine_error:
                        print(f"[moe] streaming refine failed, retrying: {refine_error}")
                    refined_result = await asyncio.to_thread(
                        llm_chat_safe,
                        [{"role": "user", "content": refined_prompt}],
                        orchestrator_model,
                        ollama_url,
                        read_timeout=600.0,
                        num_ctx=MOE_NUM_CTX,
                        error_prefix="[synthesis error",
                    )
                    _capture("synthesis_refine", refined_result)
                    refined = str(refined_result.get("content") or "").strip()
            else:
                refined_result = await asyncio.to_thread(
                    llm_chat_safe,
                    [{"role": "user", "content": refined_prompt}],
                    orchestrator_model,
                    ollama_url,
                    read_timeout=600.0,
                    num_ctx=MOE_NUM_CTX,
                    error_prefix="[synthesis error",
                )
                _capture("synthesis_refine", refined_result)
                refined = str(refined_result.get("content") or "").strip()
            # A failed refine returns its error text as content; keep the
            # good first-pass synthesis instead of replacing it with that.
            if refined and not refined.startswith("[synthesis error"):
                synthesis = refined
        if usage:
            await emit({"type": "moe_usage", **_usage_totals(usage)})

    timings["total"] = time.monotonic() - t_start

    # ── Bibliography + inline citations from every web source the agents saw ──
    citation_payload: dict | None = None
    try:
        from palimind.generative.citation import finalize_citations, parse_web_sources
        from palimind.research import dedupe_sources, score_sources, sources_from_collected

        raw_sources = sources_from_collected(collected_sources) + parse_web_sources(briefing)
        citation_sources = score_sources(dedupe_sources(raw_sources))
        if citation_sources and synthesis:
            result = finalize_citations(synthesis, citation_sources)
            synthesis = result.text
            citation_payload = result.to_dict()
    except Exception as e:  # noqa: BLE001 - citations are best-effort
        print(f"[moe] citation pass failed: {e}")

    await emit({"type": "complete"})
    return {
        "plan": plan,
        "outputs": agent_outputs,
        "synthesis": synthesis,
        "synthesis_streamed": synthesis_streamed,
        "route": route,
        "usage": usage,
        "timings": timings,
        "citations": citation_payload,
    }
