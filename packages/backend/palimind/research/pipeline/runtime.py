"""Runtime helpers: budgets, retrying LLM calls, JSON repair."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from palimind.research.pipeline.prompt_loader import render_prompt
from palimind.research.pipeline.schema import extract_json

_ERROR_PREFIXES = ("[LLM error", "[research-planner error", "[deep-synthesis error")


def looks_like_llm_error(content: str) -> bool:
    text = str(content or "").strip()
    return not text or text.startswith(_ERROR_PREFIXES)


@dataclass
class Budget:
    """Mutable budget shared by all agents in one run."""

    max_tokens: int = 0
    max_tool_calls: int = 0
    wall_clock_seconds: float = 0.0
    spent_tokens: int = 0
    spent_tool_calls: int = 0
    started_at: float = 0.0

    def __post_init__(self) -> None:
        if not self.started_at:
            self.started_at = time.monotonic()

    @property
    def deadline(self) -> float:
        if self.wall_clock_seconds <= 0:
            return float("inf")
        return self.started_at + self.wall_clock_seconds

    def expired(self) -> bool:
        return time.monotonic() >= self.deadline

    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def remaining_tokens(self) -> int:
        if self.max_tokens <= 0:
            return 10**9
        return max(0, self.max_tokens - self.spent_tokens)

    def remaining_tool_calls(self) -> int:
        if self.max_tool_calls <= 0:
            return 10**9
        return max(0, self.max_tool_calls - self.spent_tool_calls)

    def can_spend(self, *, tokens: int = 0, tool_calls: int = 0, seconds: float = 0.0) -> bool:
        if self.expired():
            return False
        if self.remaining_tokens() <= 0 and tokens > 0:
            return False
        if self.remaining_tool_calls() <= 0 and tool_calls > 0:
            return False
        if seconds and self.remaining_seconds() <= 0:
            return False
        return True

    def spend(self, *, tokens: int = 0, tool_calls: int = 0) -> None:
        self.spent_tokens += max(0, int(tokens))
        self.spent_tool_calls += max(0, int(tool_calls))

    def capture_usage(self, result: dict | None) -> int:
        usage = (result or {}).get("usage") or {}
        tokens = int(usage.get("prompt_tokens", 0) or 0) + int(
            usage.get("completion_tokens", 0) or 0
        )
        self.spend(tokens=tokens)
        return tokens


async def call_llm(
    messages: list[dict],
    model: str,
    url: str,
    *,
    llm_fn: Callable[..., dict[str, Any]],
    timeout: float = 300.0,
    retries: int = 2,
    backoff: float = 0.8,
    budget: Budget | None = None,
    budget_key: str = "",
    **kwargs: Any,
) -> dict[str, Any]:
    """Run the synchronous LLM client in a thread with timeout and retries."""
    last_result: dict[str, Any] = {"content": "", "usage": {}}
    attempts = max(0, int(retries)) + 1
    for attempt in range(attempts):
        if budget is not None and budget.expired():
            return {"content": "[LLM error: research wall-clock budget exhausted]", "usage": {}}
        if budget is not None and budget.max_tokens and budget.remaining_tokens() <= 0:
            return {"content": "[LLM error: research token budget exhausted]", "usage": {}}
        call_timeout = timeout
        if budget is not None:
            call_timeout = min(timeout, max(1.0, budget.remaining_seconds()))
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(llm_fn, messages, model, url, **kwargs),
                timeout=call_timeout,
            )
        except TimeoutError:
            last_result = {"content": "[LLM error: timed out]", "usage": {}}
        except Exception as exc:  # noqa: BLE001 - surfaced as an in-band error
            last_result = {"content": f"[LLM error: {exc}]", "usage": {}}
        else:
            content = str(result.get("content") or "")
            if not looks_like_llm_error(content):
                if budget is not None:
                    budget.capture_usage(result)
                return result
            last_result = result
        if attempt < attempts - 1:
            delay = max(0.0, float(backoff)) * (2**attempt)
            if budget is not None:
                delay = min(delay, max(0.0, budget.remaining_seconds()))
            if delay:
                await asyncio.sleep(delay)
    return last_result


async def parse_with_repair(
    raw: str,
    validator: Callable[[Any], tuple[dict, list[str]]],
    *,
    llm_fn: Callable[..., dict[str, Any]] | None = None,
    model: str = "",
    url: str = "",
    expected_kind: str = "object",
    schema: str = "{}",
    timeout: float = 120.0,
    retries: int = 1,
    budget: Budget | None = None,
) -> tuple[dict | None, list[str]]:
    """Parse JSON, call *validator*, and make one model-assisted repair pass."""
    data = extract_json(raw)
    if data is not None:
        validated, errors = validator(data)
        if not errors:
            return validated, []
    else:
        validated, errors = None, ["response was not valid JSON"]

    if llm_fn is None or not model or (budget is not None and not budget.can_spend(tokens=1)):
        return validated, errors

    repair_prompt = render_prompt(
        "json_repair",
        expected_kind=expected_kind,
        schema=schema,
        raw=str(raw or "")[:12000],
    )
    repair = await call_llm(
        [{"role": "user", "content": repair_prompt}],
        model,
        url,
        llm_fn=llm_fn,
        timeout=timeout,
        retries=retries,
        budget=budget,
        budget_key="json_repair",
        format="json",
        temperature=0.0,
        error_prefix="[json-repair error",
    )
    repaired = extract_json(str(repair.get("content") or ""))
    if repaired is None:
        return validated, errors
    validated, repair_errors = validator(repaired)
    if repair_errors:
        return validated, errors + repair_errors
    return validated, []


def dumps_compact(data: Any, *, limit: int = 24000) -> str:
    try:
        return json.dumps(data, ensure_ascii=False, indent=2)[:limit]
    except (TypeError, ValueError):
        return "[]"
