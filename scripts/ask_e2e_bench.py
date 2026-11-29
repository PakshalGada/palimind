#!/usr/bin/env python3
"""End-to-end FlashAsk benchmark: time-to-first-token and total answer time.

Runs the real Ask pipelines against a local Ollama model, so the numbers
include prefill and generation, not just retrieval.

    .venv/bin/python scripts/ask_e2e_bench.py --model gemma4:e2b
    .venv/bin/python scripts/ask_e2e_bench.py --model qwen3.5:4b --json benchmarks/flashask-e2e.json

The fixture is indexed with the configured embedding model (bge-m3 by
default). Both pipelines share the same query embedding so the comparison is
about answer assembly, not embedding-cache luck.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import tempfile
import time
from pathlib import Path

DOCS = {
    "annual_report_2023.md": """# Revenue

Total revenue was 4.2 billion in 2023, up 12% year over year.

# Risk Factors

Supply chain concentration is the principal risk. A second risk is currency
volatility in the European market.

# Outlook

Management expects revenue of 4.8 billion in 2024.
""",
    "policy_manual.md": """# Data Retention

Audit logs are retained for seven years. Incident records are retained for
three years.

# Access Control

Production access requires multi-factor authentication and manager approval.
""",
    "product_spec.md": """# Pricing

The starter plan costs 19 dollars per month. The team plan costs 49 dollars
per seat per month.

# Limits

The starter plan includes 5 projects. The team plan includes unlimited
projects.
""",
    "meeting_notes.md": """# Decisions

The team approved the new pricing page on March 4, 2024. Launch moved to
April 15, 2024.

# Actions

Priya owns the rollout checklist. Sam owns the analytics dashboard.
""",
    "research_paper.md": """# Abstract

We compare two retrieval strategies. The first uses dense vectors; the second
uses keyword matching.

# Results

Dense retrieval reached 0.81 recall at ten. Keyword retrieval reached 0.64
recall at ten.

# Conclusion

Hybrid fusion outperformed either strategy alone.
""",
}

QUERIES = [
    "How long are audit logs retained?",
    "What was total revenue in 2023?",
    "What does the starter plan cost?",
    "When did the beta ship?",
    "Who owns the rollout checklist?",
    "What are the principal risk factors?",
    "Compare dense and keyword retrieval",
    "What is required for production access?",
]


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


def _fixture(copies: int = 1) -> Path:
    from palimind.config import load_config, save_config
    from palimind.rag.indexing import initialize_index, update_index

    root = Path(tempfile.mkdtemp(prefix="flashask-e2e-"))
    initialize_index(root)
    config = load_config(root)
    config["chat_model"] = "gemma4:e2b"
    save_config(root, config)
    for copy in range(max(1, copies)):
        for name, body in DOCS.items():
            filename = name if copy == 0 else f"c{copy:02d}-{name}"
            (root / filename).write_text(body, encoding="utf-8")
    update_index(root)
    return root


async def _consume(response) -> dict:
    """Run one SSE response and return first-token and total latency."""
    started = time.perf_counter()
    ttft_ms = 0.0
    tokens = 0
    text = ""
    restarted = False
    instant = False
    early_exit = False
    stages: dict = {}
    async for chunk in response.body_iterator:
        for line in str(chunk).splitlines():
            if not line.startswith("data: "):
                continue
            try:
                event = json.loads(line[6:])
            except (TypeError, ValueError):
                continue
            if event.get("type") == "reasoning":
                detail = str(event.get("text") or "")
                if "restarting" in detail:
                    restarted = True
                if "Instant extractive" in detail:
                    instant = True
                if "FTS early answer" in detail:
                    early_exit = True
            if event.get("type") == "ask_timings":
                stages = dict(event.get("stages") or {})
                early_exit = early_exit or bool(event.get("early_exit"))
            if event.get("type") == "token":
                if not ttft_ms:
                    ttft_ms = (time.perf_counter() - started) * 1000
                tokens += 1
                text += str(event.get("text") or "")
    return {
        "ttft_ms": round(ttft_ms, 1),
        "total_ms": round((time.perf_counter() - started) * 1000, 1),
        "tokens": tokens,
        "chars": len(text),
        "restarted": restarted,
        "instant": instant,
        "early_exit": early_exit,
        "stages": stages,
    }


async def _warm(model: str, url: str) -> None:
    from palimind.generative.responder import aiter_stream, generate_response_stream

    stream = generate_response_stream(
        "Say OK.",
        "",
        [],
        url,
        model,
        "You are a benchmark warmup.",
        is_chat_only=True,
        num_predict=4,
        keep_alive="30m",
    )
    async for _ in aiter_stream(stream):
        pass


async def main() -> int:
    parser = argparse.ArgumentParser(description="FlashAsk end-to-end benchmark")
    parser.add_argument("--model", default="gemma4:e2b")
    parser.add_argument("--json", default="")
    parser.add_argument("--queries", type=int, default=len(QUERIES))
    parser.add_argument("--copies", type=int, default=1, help="Corpus multiplier")
    args = parser.parse_args()

    from palimind.ask.flash import clear_flash_cache
    from palimind.ask.stream import flash_ask_stream
    from palimind.config import load_config
    from palimind.core.embedder import generate_embeddings_batch
    from palimind.document.stream import document_mode_stream
    from palimind.rag.retrieve import clear_search_cache

    root = _fixture(args.copies)
    config = load_config(root)
    url = str(config.get("ollama_base_url") or "http://localhost:11434")
    embed_model = str(config.get("embed_model") or "bge-m3")
    queries = QUERIES[: max(1, args.queries)]

    await _warm(args.model, url)

    fast: list[dict] = []
    baseline: list[dict] = []
    for query in queries:
        # Shared warm embedding so both pipelines start from equal footing.
        generate_embeddings_batch([query], url, embed_model, root)

        clear_flash_cache()
        fast.append(
            await _consume(
                await flash_ask_stream(
                    query,
                    None,
                    [],
                    None,
                    url,
                    args.model,
                    root,
                )
            )
        )

        clear_search_cache(root)
        baseline.append(
            await _consume(
                await document_mode_stream(
                    query,
                    None,
                    None,
                    None,
                    None,
                    url,
                    args.model,
                    root,
                    "false",
                    rag_mode="auto",
                )
            )
        )

    def summary(rows: list[dict]) -> dict:
        return {
            "ttft_p50_ms": round(statistics.median([r["ttft_ms"] for r in rows]), 1),
            "ttft_p95_ms": round(_percentile([r["ttft_ms"] for r in rows], 0.95), 1),
            "total_p50_ms": round(statistics.median([r["total_ms"] for r in rows]), 1),
            "total_p95_ms": round(_percentile([r["total_ms"] for r in rows], 0.95), 1),
            "tokens_mean": round(statistics.mean([r["tokens"] for r in rows]), 1),
            "instant_answers": sum(1 for r in rows if r.get("instant")),
            "early_exits": sum(1 for r in rows if r.get("early_exit")),
            "speculative_restarts": sum(1 for r in rows if r.get("restarted")),
            "stages_p50_ms": {
                key: round(
                    statistics.median(
                        [float(r.get("stages", {}).get(key) or 0) for r in rows]
                    ),
                    1,
                )
                for key in ("fts_ms", "summary_ms", "embed_ms", "vector_ms", "compress_ms")
            },
        }

    report = {
        "model": args.model,
        "queries": len(queries),
        "fast": summary(fast),
        "baseline": summary(baseline),
        "per_query": [
            {"query": q, "fast": f, "baseline": b}
            for q, f, b in zip(queries, fast, baseline, strict=False)
        ],
    }
    report["ttft_speedup"] = round(
        report["baseline"]["ttft_p50_ms"] / max(0.1, report["fast"]["ttft_p50_ms"]), 2
    )
    report["total_speedup"] = round(
        report["baseline"]["total_p50_ms"] / max(0.1, report["fast"]["total_p50_ms"]), 2
    )

    print(f"FlashAsk end-to-end benchmark · model={args.model}")
    print(f"  queries                 {len(queries)}")
    print(f"  fast TTFT p50/p95       {report['fast']['ttft_p50_ms']} / {report['fast']['ttft_p95_ms']} ms")
    print(f"  base TTFT p50/p95       {report['baseline']['ttft_p50_ms']} / {report['baseline']['ttft_p95_ms']} ms")
    print(f"  fast total p50          {report['fast']['total_p50_ms']} ms")
    print(f"  base total p50          {report['baseline']['total_p50_ms']} ms")
    print(f"  TTFT speedup            {report['ttft_speedup']}x")
    print(f"  total speedup           {report['total_speedup']}x")
    print(f"  fast tokens mean        {report['fast']['tokens_mean']}")
    print(f"  instant answers         {report['fast']['instant_answers']}/{len(queries)}")
    print(f"  FTS early answers       {report['fast']['early_exits']}/{len(queries)}")
    print(f"  speculative restarts    {report['fast']['speculative_restarts']}")
    print(f"  stage p50 (ms)          {report['fast']['stages_p50_ms']}")

    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"report written to {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
