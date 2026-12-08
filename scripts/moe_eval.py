#!/usr/bin/env python3
"""Small MoE evaluation harness: single-model baseline vs MoE v2.

Runs a fixed prompt set through one baseline chat call and through the v2
Router → Experts → Critic → Synthesizer pipeline, then reports rubric quality,
latency and token/cost estimates. Results are written to JSON.

Usage:
    python scripts/moe_eval.py --ollama-url http://localhost:11434 \
        --chat-model qwen3:8b --orchestrator-model qwen3:8b \
        --worker-model qwen3:4b --root . --limit 6

The harness is intentionally dependency-free beyond the app itself. Quality is
an LLM rubric score (1-5); treat it as directional, not a benchmark.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent


def _usage_totals(usage: dict[str, Any]) -> dict[str, int]:
    prompt = completion = 0
    for entry in usage.values():
        if not isinstance(entry, dict):
            continue
        prompt += int(entry.get("prompt_tokens", 0) or 0)
        completion += int(entry.get("completion_tokens", 0) or 0)
    return {"prompt_tokens": prompt, "completion_tokens": completion}


def _cost(usage: dict[str, int]) -> float:
    try:
        from palimind.agents.pricing import estimate_cost_usd

        return estimate_cost_usd(usage)
    except Exception:  # noqa: BLE001
        return 0.0


def _judge_prompt(question: str, answer: str) -> str:
    return f"""You are evaluating an AI answer. Score it from 1 to 5 on:
- correctness and factual support
- completeness relative to the question
- clarity and structure
- honesty about uncertainty (do not reward confident guessing)

Question:
{question}

Answer:
{answer}

Return ONLY JSON:
{{"score": 1-5, "rationale": "<one or two sentences>"}}"""


def judge_answer(
    question: str,
    answer: str,
    *,
    model: str,
    ollama_url: str,
) -> dict[str, Any]:
    from palimind.llm.mixture_of_expert.llm import llm_chat_safe
    from palimind.llm.mixture_of_expert.structured import extract_json

    result = llm_chat_safe(
        [{"role": "user", "content": _judge_prompt(question, answer)}],
        model,
        ollama_url,
        format="json",
        temperature=0.0,
        num_predict=250,
        read_timeout=90.0,
        error_prefix="[judge error",
    )
    payload = extract_json(str(result.get("content") or ""))
    if isinstance(payload, dict):
        try:
            score = float(payload.get("score"))
        except (TypeError, ValueError):
            score = 0.0
        return {
            "score": max(0.0, min(5.0, score)),
            "rationale": str(payload.get("rationale") or "")[:600],
            "usage": result.get("usage") or {},
        }
    return {
        "score": 0.0,
        "rationale": "judge output invalid",
        "usage": result.get("usage") or {},
    }


def run_baseline(
    prompt: str,
    *,
    model: str,
    ollama_url: str,
) -> dict[str, Any]:
    from palimind.llm.mixture_of_expert.llm import llm_chat_safe

    started = time.monotonic()
    result = llm_chat_safe(
        [
            {
                "role": "system",
                "content": "You are a helpful, accurate AI assistant. State uncertainty honestly.",
            },
            {"role": "user", "content": prompt},
        ],
        model,
        ollama_url,
        read_timeout=300.0,
        error_prefix="[baseline error",
    )
    return {
        "answer": str(result.get("content") or ""),
        "usage": {"baseline": result.get("usage") or {}},
        "latency": time.monotonic() - started,
    }


async def run_moe(
    prompt: str,
    *,
    ollama_url: str,
    orchestrator_model: str,
    worker_model: str,
    root: Path | None,
) -> dict[str, Any]:
    from palimind.llm.mixture_of_expert.pipeline_v2 import run_moe_pipeline_v2

    started = time.monotonic()
    result = await run_moe_pipeline_v2(
        prompt,
        ollama_url=ollama_url,
        orchestrator_model=orchestrator_model,
        worker_model=worker_model,
        num_workers=4,
        root=root,
        stream_synthesis=False,
    )
    return {
        "answer": str(result.get("synthesis") or ""),
        "usage": result.get("usage") or {},
        "latency": time.monotonic() - started,
        "router": result.get("route"),
        "critic": result.get("critic"),
        "trace": result.get("trace"),
        "expert_results": result.get("expert_results"),
    }


def _avg(values: list[float]) -> float:
    return round(sum(values) / len(values), 3) if values else 0.0


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    categories = sorted({row["category"] for row in rows})
    summary: dict[str, Any] = {}
    for category in categories + ["all"]:
        subset = [
            row for row in rows if category == "all" or row["category"] == category
        ]
        baseline_scores = [
            row["baseline"]["judge"]["score"]
            for row in subset
            if row["baseline"].get("judge")
        ]
        moe_scores = [
            row["moe"]["judge"]["score"] for row in subset if row["moe"].get("judge")
        ]
        summary[category] = {
            "n": len(subset),
            "baseline_quality": _avg(baseline_scores),
            "moe_quality": _avg(moe_scores),
            "quality_delta": round(_avg(moe_scores) - _avg(baseline_scores), 3),
            "baseline_latency_s": _avg([row["baseline"]["latency"] for row in subset]),
            "moe_latency_s": _avg([row["moe"]["latency"] for row in subset]),
            "baseline_tokens": sum(
                sum(_usage_totals(row["baseline"]["usage"]).values()) for row in subset
            ),
            "moe_tokens": sum(
                sum(_usage_totals(row["moe"]["usage"]).values()) for row in subset
            ),
        }
        summary[category]["baseline_cost_usd"] = round(
            sum(_cost(_usage_totals(row["baseline"]["usage"])) for row in subset), 6
        )
        summary[category]["moe_cost_usd"] = round(
            sum(
                _cost(
                    {
                        "prompt_tokens": _usage_totals(row["moe"]["usage"])[
                            "prompt_tokens"
                        ],
                        "completion_tokens": _usage_totals(row["moe"]["usage"])[
                            "completion_tokens"
                        ],
                    }
                )
                for row in subset
            ),
            6,
        )
    return summary


def print_summary(summary: dict[str, Any]) -> None:
    print(
        "\ncategory        n   base Q  MoE Q   ΔQ     base s  MoE s   base tok  MoE tok"
    )
    for category, data in summary.items():
        print(
            f"{category:<14} {data['n']:>2}   {data['baseline_quality']:>6.2f} "
            f"{data['moe_quality']:>6.2f}  {data['quality_delta']:>+5.2f}  "
            f"{data['baseline_latency_s']:>6.1f}  {data['moe_latency_s']:>6.1f}  "
            f"{data['baseline_tokens']:>8}  {data['moe_tokens']:>8}"
        )


async def main_async(args: argparse.Namespace) -> int:
    prompts = json.loads(Path(args.prompts).read_text(encoding="utf-8"))
    if args.category:
        prompts = [row for row in prompts if row.get("category") == args.category]
    if args.limit:
        prompts = prompts[: args.limit]
    if args.dry_run:
        for row in prompts:
            print(f"[{row['category']}] {row['id']}: {row['prompt']}")
        return 0

    root = Path(args.root).expanduser().resolve() if args.root else None
    rows: list[dict[str, Any]] = []
    for index, row in enumerate(prompts, start=1):
        print(f"[{index}/{len(prompts)}] {row['category']} {row['id']}", flush=True)
        baseline = await asyncio.to_thread(
            run_baseline,
            row["prompt"],
            model=args.chat_model,
            ollama_url=args.ollama_url,
        )
        baseline["judge"] = await asyncio.to_thread(
            judge_answer,
            row["prompt"],
            baseline["answer"],
            model=args.judge_model or args.chat_model,
            ollama_url=args.ollama_url,
        )
        moe = await run_moe(
            row["prompt"],
            ollama_url=args.ollama_url,
            orchestrator_model=args.orchestrator_model or args.chat_model,
            worker_model=args.worker_model or args.chat_model,
            root=root,
        )
        moe["judge"] = await asyncio.to_thread(
            judge_answer,
            row["prompt"],
            moe["answer"],
            model=args.judge_model or args.chat_model,
            ollama_url=args.ollama_url,
        )
        rows.append(
            {
                "id": row["id"],
                "category": row["category"],
                "prompt": row["prompt"],
                "baseline": baseline,
                "moe": moe,
            }
        )

    summary = summarize(rows)
    print_summary(summary)
    payload = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "config": {
            "ollama_url": args.ollama_url,
            "chat_model": args.chat_model,
            "orchestrator_model": args.orchestrator_model,
            "worker_model": args.worker_model,
            "judge_model": args.judge_model or args.chat_model,
            "root": str(root) if root else None,
        },
        "summary": summary,
        "rows": rows,
    }
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\nwrote {output}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ollama-url", default="http://localhost:11434")
    parser.add_argument("--chat-model", required=False, default="qwen3:8b")
    parser.add_argument("--orchestrator-model", default="")
    parser.add_argument("--worker-model", default="")
    parser.add_argument("--judge-model", default="")
    parser.add_argument(
        "--root", default="", help="workspace for MoE tools/config (optional)"
    )
    parser.add_argument("--prompts", default=str(ROOT / "moe_eval_prompts.json"))
    parser.add_argument(
        "--category", default="", help="coding|reasoning|factual|creative"
    )
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--out", default="moe_eval_results.json")
    parser.add_argument("--dry-run", action="store_true")
    return asyncio.run(main_async(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
