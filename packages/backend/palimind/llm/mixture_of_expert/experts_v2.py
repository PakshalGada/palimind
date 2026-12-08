"""Independent, config-driven experts for the MoE v2 pipeline.

Experts run through the existing tool-capable agent runtime, but each one gets
its own persona prompt, temperature, model override and tool allowlist. The
orchestrator enforces timeouts, retries and graceful degradation.
"""

from __future__ import annotations

import asyncio
import dataclasses
import time
from collections.abc import Callable
from typing import Any

from palimind.llm.mixture_of_expert.expert_registry import ExpertDefinition
from palimind.llm.mixture_of_expert.planner import _is_agent_failure
from palimind.llm.mixture_of_expert.prompt_store import render_prompt
from palimind.llm.mixture_of_expert.structured import (
    clamp_confidence,
    coerce_str_list,
    extract_json,
)

AgentRunner = Callable[..., str]


@dataclasses.dataclass
class _ExpertRuntime:
    """Minimal object satisfying run_agent's definition interface."""

    temperature: float
    context_budget: int = 0
    backup_models: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    provider: str = ""


def _default_agent_runner(
    agent_id: int, sub_task: dict, model: str, url: str, **kwargs: Any
) -> str:
    from palimind.llm.mixture_of_expert.agents import run_agent

    return run_agent(agent_id, sub_task, model, url, **kwargs)


def expert_system_prompt(expert: ExpertDefinition) -> str:
    return render_prompt(
        "expert_base.md",
        expert_name=expert.name,
        specialty=expert.specialty,
    )


def failed_result(
    expert: ExpertDefinition,
    *,
    model: str,
    error: str,
    latency: float = 0.0,
    usage: dict[str, int] | None = None,
) -> dict[str, Any]:
    return {
        "id": expert.id,
        "name": expert.name,
        "model": model,
        "status": "failed",
        "answer": "",
        "key_points": [],
        "assumptions": [],
        "uncertainties": [],
        "confidence": 0.0,
        "confidence_reason": error,
        "error": error,
        "latency": latency,
        "usage": usage or {},
    }


def parse_expert_output(text: str, expert: ExpertDefinition) -> dict[str, Any]:
    """Turn an expert's final text into the shared structured shape."""
    raw = str(text or "").strip()
    if _is_agent_failure(raw):
        return failed_result(expert, model="", error=raw or "empty expert output")

    payload = extract_json(raw)
    if isinstance(payload, dict) and not str(payload.get("answer") or "").strip():
        if str(payload.get("error") or "").strip():
            return failed_result(expert, model="", error=str(payload.get("error") or "").strip())
    if isinstance(payload, dict) and str(payload.get("answer") or "").strip():
        answer = str(payload.get("answer") or "").strip()
        return {
            "id": expert.id,
            "name": expert.name,
            "model": "",
            "status": "ok",
            "answer": answer,
            "key_points": coerce_str_list(payload.get("key_points")),
            "assumptions": coerce_str_list(payload.get("assumptions")),
            "uncertainties": coerce_str_list(payload.get("uncertainties")),
            "confidence": clamp_confidence(payload.get("confidence")),
            "confidence_reason": str(payload.get("confidence_reason") or "").strip()[:500],
            "error": "",
            "latency": 0.0,
            "usage": {},
        }

    # A model that ignored the JSON contract still produced something useful.
    # Keep it, but mark confidence low so the critic/synthesizer can weigh it.
    if not raw:
        return failed_result(expert, model="", error="empty expert output")
    return {
        "id": expert.id,
        "name": expert.name,
        "model": "",
        "status": "ok",
        "answer": raw,
        "key_points": [],
        "assumptions": [],
        "uncertainties": ["Expert did not return the requested structured JSON."],
        "confidence": 0.45,
        "confidence_reason": "Unstructured answer; confidence capped.",
        "error": "",
        "latency": 0.0,
        "usage": {},
    }


async def run_expert(
    expert: ExpertDefinition,
    query: str,
    *,
    agent_id: int,
    worker_model: str,
    ollama_url: str,
    agent_runner: AgentRunner | None = None,
    briefing: str = "",
    history_context: str = "",
    attachment_context: str = "",
    on_step: Callable[[str], None] | None = None,
    event_cb: Callable[[str, dict], Any] | None = None,
    timeout: float | None = None,
    repair_note: str = "",
) -> dict[str, Any]:
    """Run one expert once (no retry), enforcing an optional timeout."""
    runner = agent_runner or _default_agent_runner
    model = expert.model or worker_model
    system_prompt = expert_system_prompt(expert)
    if repair_note:
        system_prompt = f"{system_prompt}\n\n{repair_note}"
    sub_task = {
        "agent_id": agent_id,
        "label": expert.name,
        "task": query,
        "tools": list(expert.tools),
        "context": "",
        "restrict_tools": True,
    }
    usage: dict[str, int] = {}

    def _usage_cb(values: dict) -> None:
        usage.update(values or {})

    started = time.monotonic()
    try:
        call = asyncio.to_thread(
            runner,
            agent_id,
            sub_task,
            model,
            ollama_url,
            None,
            on_step,
            definition=_ExpertRuntime(temperature=expert.temperature),
            extra_system_prompt=system_prompt,
            event_cb=event_cb,
            briefing=briefing,
            history_context=history_context,
            attachment_context=attachment_context,
            usage_cb=_usage_cb,
            token_stream=False,
        )
        if timeout and timeout > 0:
            text = await asyncio.wait_for(call, timeout=timeout)
        else:
            text = await call
    except TimeoutError:
        return failed_result(
            expert,
            model=model,
            error=f"timed out after {timeout:.0f}s" if timeout else "timed out",
            latency=time.monotonic() - started,
            usage=usage,
        )
    except Exception as exc:  # noqa: BLE001 - one expert must not sink the run
        return failed_result(
            expert,
            model=model,
            error=str(exc) or exc.__class__.__name__,
            latency=time.monotonic() - started,
            usage=usage,
        )

    result = parse_expert_output(text, expert)
    result["model"] = model
    result["latency"] = time.monotonic() - started
    result["usage"] = usage
    result["raw"] = str(text or "")[:4000]
    return result


async def run_expert_with_retries(
    expert: ExpertDefinition,
    query: str,
    *,
    agent_id: int,
    worker_model: str,
    ollama_url: str,
    retries: int = 1,
    timeout: float | None = None,
    backoff: float = 0.5,
    **kwargs: Any,
) -> dict[str, Any]:
    """Run an expert with bounded retries and exponential backoff."""
    attempts = max(0, int(retries)) + 1
    last: dict[str, Any] | None = None
    repair_note = ""
    for attempt in range(attempts):
        result = await run_expert(
            expert,
            query,
            agent_id=agent_id,
            worker_model=worker_model,
            ollama_url=ollama_url,
            timeout=timeout,
            repair_note=repair_note,
            **kwargs,
        )
        last = result
        if result.get("status") == "ok":
            unstructured = any(
                "structured JSON" in str(item) for item in (result.get("uncertainties") or [])
            )
            if not unstructured:
                return result
            if attempt + 1 < attempts:
                repair_note = (
                    "Your previous response was not valid structured JSON. "
                    "Return ONLY the JSON object specified in OUTPUT FORMAT, "
                    "with no prose before or after it."
                )
                await asyncio.sleep(min(backoff * (2**attempt), 4.0))
                continue
            return result
        if attempt + 1 < attempts:
            await asyncio.sleep(min(backoff * (2**attempt), 4.0))
    return last or failed_result(expert, model=worker_model, error="expert did not run")
