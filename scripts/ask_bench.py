#!/usr/bin/env python3
"""FlashAsk retrieval benchmark.

Measures the fast Ask path against the existing hybrid pipeline without
calling a language model. The numbers are retrieval latency and context size,
which are the parts this tool controls regardless of the user's model.

    .venv/bin/python scripts/ask_bench.py
    .venv/bin/python scripts/ask_bench.py --live
    .venv/bin/python scripts/ask_bench.py --space ~/Documents/Research

The default mode uses deterministic hash embeddings so it runs offline; treat
it as a plumbing/regression check. ``--live`` uses the configured Ollama
embedding model for meaningful timing.
"""

from __future__ import annotations

import argparse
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

# Vendors

Vendors must complete a security review before onboarding.
""",
    "product_spec.md": """# Pricing

The starter plan costs 19 dollars per month. The team plan costs 49 dollars
per seat per month.

# Limits

The starter plan includes 5 projects. The team plan includes unlimited
projects.

# Roadmap

Offline mode is planned for the fourth quarter.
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
    "project_notes.md": """# Timeline

Kickoff was January 8, 2024. The beta shipped February 20, 2024.

# Open Questions

Do we need an enterprise tier? Should onboarding be self-serve?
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
    "What revenue does management expect in 2024?",
    "What is required for production access?",
    "Why did hybrid fusion win?",
]


def _fake_embeddings(texts, _url=None, _model=None, root=None, **kwargs):
    return [[0.01 * ((sum(ord(c) for c in str(text)) % 7) + 1)] * 8 for text in texts]


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, round(fraction * (len(ordered) - 1))))
    return ordered[index]


def _build_fixture(copies: int = 1, *, fake: bool = True) -> Path:
    from palimind.config import load_config, save_config
    from palimind.rag.indexing import initialize_index, update_index

    root = Path(tempfile.mkdtemp(prefix="flashask-bench-"))
    initialize_index(root)
    if fake:
        config = load_config(root)
        config["embed_model"] = "bench-fake"
        save_config(root, config)
    for copy in range(max(1, copies)):
        for name, body in DOCS.items():
            filename = name if copy == 0 else f"c{copy:03d}-{name}"
            (root / filename).write_text(body, encoding="utf-8")
    update_index(root)
    return root


def main() -> int:
    parser = argparse.ArgumentParser(description="FlashAsk retrieval benchmark")
    parser.add_argument("--space", default="", help="Existing indexed space to query")
    parser.add_argument("--live", action="store_true", help="Use real Ollama embeddings")
    parser.add_argument(
        "--copies", type=int, default=1, help="Synthetic corpus size multiplier"
    )
    parser.add_argument("--json", default="", help="Write the report to this path")
    args = parser.parse_args()

    if not args.live:
        from palimind.core import embedder
        from palimind.rag import indexing, retrieve
        from palimind.storage import vector_store

        embedder.generate_embeddings_batch = _fake_embeddings
        indexing.generate_embeddings_batch = _fake_embeddings
        # The fixture index is 8-dimensional; silence the real-model check.
        retrieve.index_compatibility_error = lambda *a, **k: None
        vector_store.index_compatibility_error = lambda *a, **k: None

    from palimind.ask.flash import clear_flash_cache, fast_ask
    from palimind.config import load_config
    from palimind.rag.retrieve import clear_search_cache, hybrid_search

    root = (
        Path(args.space).expanduser()
        if args.space
        else _build_fixture(args.copies, fake=not args.live)
    )
    config = load_config(root)
    embed_model = (
        str(config.get("embed_model") or "bge-m3")
        if args.live
        else "bench-fake"
    )
    ollama_url = str(config.get("ollama_base_url") or "http://localhost:11434")
    cache_mode = "live" if args.live else "fake"

    baseline_ms: list[float] = []
    flash_ms: list[float] = []
    cold_flash_ms: list[float] = []
    cached_ms: list[float] = []
    baseline_tokens: list[int] = []
    flash_tokens: list[int] = []
    instant = 0
    early = 0

    for query in QUERIES:
        # Cold FlashAsk first: this query embedding has not been requested yet.
        clear_flash_cache()
        started = time.perf_counter()
        packet = fast_ask(
            root,
            query,
            ollama_url=ollama_url,
            embed_model=embed_model,
        )
        cold_flash_ms.append((time.perf_counter() - started) * 1000)
        if packet.get("instant"):
            instant += 1
        if packet.get("early_exit"):
            early += 1

        # Warm comparison: the query embedding is now shared by both pipelines.
        clear_flash_cache()
        started = time.perf_counter()
        packet = fast_ask(
            root,
            query,
            ollama_url=ollama_url,
            embed_model=embed_model,
        )
        flash_ms.append((time.perf_counter() - started) * 1000)
        flash_tokens.append(len(str(packet["context"].get("content") or "")) // 4)

        clear_search_cache(root)
        started = time.perf_counter()
        context = hybrid_search(
            root,
            query,
            limit=10,
            ollama_url=ollama_url,
            embed_model=embed_model,
            query_rewrite_enabled=False,
        )
        baseline_ms.append((time.perf_counter() - started) * 1000)
        baseline_tokens.append(len(str(context.get("content") or "")) // 4)

        started = time.perf_counter()
        fast_ask(root, query, ollama_url=ollama_url, embed_model=embed_model)
        cached_ms.append((time.perf_counter() - started) * 1000)

    report = {
        "mode": cache_mode,
        "space": str(root),
        "queries": len(QUERIES),
        "baseline": {
            "p50_ms": round(statistics.median(baseline_ms), 1),
            "p95_ms": round(_percentile(baseline_ms, 0.95), 1),
            "mean_context_tokens": round(statistics.mean(baseline_tokens), 1),
        },
        "flash": {
            "cold_p50_ms": round(statistics.median(cold_flash_ms), 1),
            "p50_ms": round(statistics.median(flash_ms), 1),
            "p95_ms": round(_percentile(flash_ms, 0.95), 1),
            "cached_p50_ms": round(statistics.median(cached_ms), 1),
            "mean_context_tokens": round(statistics.mean(flash_tokens), 1),
            "instant_answers": instant,
            "early_exits": early,
        },
    }

    speedup = (
        report["baseline"]["p50_ms"] / max(0.1, report["flash"]["p50_ms"])
        if report["flash"]["p50_ms"]
        else 0
    )
    print(f"FlashAsk benchmark ({cache_mode} embeddings)")
    print(f"  documents                {sum(1 for _ in root.rglob("*.md"))}")
    print(f"  queries                  {len(QUERIES)}")
    print(f"  baseline retrieval p50   {report['baseline']['p50_ms']} ms")
    print(f"  baseline context         {report['baseline']['mean_context_tokens']} tokens")
    print(f"  flash cold p50           {report['flash']['cold_p50_ms']} ms")
    print(f"  flash warm p50           {report['flash']['p50_ms']} ms")
    print(f"  flash p95                {report['flash']['p95_ms']} ms")
    print(f"  flash cached p50         {report['flash']['cached_p50_ms']} ms")
    print(f"  flash context            {report['flash']['mean_context_tokens']} tokens")
    print(f"  instant answers          {instant}/{len(QUERIES)}")
    print(f"  FTS early answers        {early}/{len(QUERIES)}")
    print(f"  warm retrieval speedup   {speedup:.2f}x")

    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"report written to {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
