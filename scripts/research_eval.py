#!/usr/bin/env python3
"""Deep-research eval harness.

Runs the multi-agent research pipeline over ``benchmarks/research/golden.jsonl``
and scores factual coverage, citation accuracy, source quality, coverage and
efficiency (tokens + latency).

Examples::

    python scripts/research_eval.py --fake        # deterministic, no model/network
    python scripts/research_eval.py --live        # real models + web search
    python scripts/research_eval.py --fake --fail-under 0.9

The JSON report is written to ``benchmarks/research/report-<timestamp>.json``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "packages" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from palimind.generative.citation import Source
from palimind.research.pipeline import (
    PipelineConfig,
    run_research_pipeline,
)
from palimind.research.sources import score_source


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fake", action="store_true", help="deterministic fake mode (default)")
    mode.add_argument("--live", action="store_true", help="run real models and web search")
    parser.add_argument(
        "--golden",
        type=Path,
        default=REPO_ROOT / "benchmarks/research/golden.jsonl",
    )
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=0, help="only the first N queries")
    parser.add_argument("--max-subagents", type=int, default=5)
    parser.add_argument("--timeout", type=float, default=120.0, help="per-query wall clock")
    parser.add_argument("--fail-under", type=float, default=0.0)
    parser.add_argument("--ollama-url", default="http://localhost:11434")
    parser.add_argument("--orchestrator-model", default="")
    parser.add_argument("--worker-model", default="")
    return parser.parse_args()


def load_golden(path: Path) -> list[dict]:
    rows: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def _subagent_count(complexity: str) -> int:
    return {"simple": 1, "comparison": 3, "broad": 5}.get(complexity, 3)


def _fake_llm(entry: dict):
    must_cover = list(entry.get("must_cover") or [])
    count = min(len(must_cover) or 1, _subagent_count(str(entry.get("complexity") or "comparison")))

    def fake(messages, _model, _url, **_kwargs):
        prompt = str(messages[-1]["content"])
        if "Query Clarifier" in prompt:
            return {
                "content": json.dumps(
                    {
                        "clarify": False,
                        "refined_query": entry["query"],
                        "assumptions": ["offline eval fixture"],
                        "question": "",
                    }
                ),
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }
        if "You are the Lead Researcher" in prompt:
            questions = []
            for index in range(count):
                theme = must_cover[index] if index < len(must_cover) else entry["query"]
                questions.append(
                    {
                        "id": index + 1,
                        "title": f"Area {index + 1}: {theme}",
                        "objective": f"Find sourced evidence about {theme}",
                        "output_format": "claims with figures and dates",
                        "preferred_sources": ["primary"],
                        "boundaries": "stay on this theme",
                        "tool_budget": 3,
                        "search_queries": [str(theme)],
                    }
                )
            return {
                "content": json.dumps(
                    {
                        "complexity": entry.get("complexity", "comparison"),
                        "effort": {
                            "subagents": len(questions),
                            "tool_calls_per_agent": 3,
                            "max_rounds": 1,
                        },
                        "assumptions": ["offline eval fixture"],
                        "sub_questions": questions,
                    }
                ),
                "usage": {"prompt_tokens": 20, "completion_tokens": 10},
            }
        if "You are the Report Writer" in prompt:
            lines = ["# Research report", "", "## Summary", ""]
            for index, phrase in enumerate(must_cover, start=1):
                lines.append(f"- {phrase} is supported by the collected evidence [s{index}].")
            lines.extend(["", "## Limitations", "", "Offline eval fixture; verify live."])
            return {
                "content": "\n".join(lines),
                "usage": {"prompt_tokens": 30, "completion_tokens": 20},
            }
        if "You are the Verifier" in prompt:
            return {
                "content": json.dumps({"verdict": "pass", "issues": [], "coverage_gaps": []}),
                "usage": {"prompt_tokens": 15, "completion_tokens": 5},
            }
        return {"content": "", "usage": {}}

    return fake


def _fake_run_agent(entry: dict):
    must_cover = list(entry.get("must_cover") or [])
    domains = list(entry.get("expected_domains") or [])

    def fake(agent_id, *args, **_kwargs):
        tool_context = args[16] if len(args) > 16 else {}
        collector = tool_context.get("source_collector")
        sources = []
        for index, phrase in enumerate(must_cover, start=1):
            domain = domains[(index - 1) % len(domains)] if domains else "example.com"
            url = f"https://{domain}/research/{entry['id']}/{index}"
            if isinstance(collector, list):
                collector.append(
                    {
                        "url": url,
                        "title": f"{domain} source {index}",
                        "snippet": f"Evidence about {phrase}",
                        "content": "Fetched page body with the supporting evidence.",
                    }
                )
            sources.append(
                {
                    "id": f"s{index}",
                    "url": url,
                    "title": f"{domain} source {index}",
                    "publisher": domain,
                    "date": "2026-01-01",
                    "type": "primary",
                }
            )
        findings = [
            {
                "claim": f"{phrase} is supported by current evidence.",
                "source_id": f"s{min(index + 1, len(sources))}",
                "evidence": f"Source discusses {phrase}.",
                "confidence": "high",
            }
            for index, phrase in enumerate(must_cover)
        ]
        return json.dumps(
            {
                "objective": entry["query"],
                "findings": findings,
                "sources": sources,
                "conflicts": [],
                "gaps": [],
                "queries_used": [str(phrase) for phrase in must_cover],
            }
        )

    return fake


def _live_runner():
    from palimind.llm.mixture_of_expert.agents import run_agent
    from palimind.llm.mixture_of_expert.llm import llm_chat_safe

    return llm_chat_safe, run_agent


def score_entry(entry: dict, result: dict, latency_s: float) -> dict:
    report = str(result.get("synthesis") or "")
    lower = report.lower()
    findings_text = " ".join(
        finding.get("claim", "")
        for output in result.get("outputs") or []
        for finding in output.get("findings") or []
    ).lower()
    phrases = [str(item).lower() for item in entry.get("must_cover") or []]
    covered = [phrase for phrase in phrases if phrase in lower]
    found_in_findings = [phrase for phrase in phrases if phrase in findings_text]
    citations = result.get("citations") or {}
    source_dicts = result.get("sources") or []
    quality_scores = []
    for source in source_dicts:
        quality_scores.append(
            score_source(
                Source(
                    marker=0,
                    title=str(source.get("title") or ""),
                    kind="web",
                    url=str(source.get("url") or ""),
                    snippet=str(source.get("snippet") or ""),
                    content=str(source.get("content") or ""),
                )
            )
        )
    trace = result.get("trace") or {}
    return {
        "id": entry.get("id"),
        "query": entry.get("query"),
        "complexity": entry.get("complexity"),
        "factual_accuracy": round(len(covered) / max(1, len(phrases)), 4),
        "coverage": round(len(found_in_findings) / max(1, len(phrases)), 4),
        "citation_accuracy": round(float(citations.get("accuracy", 0.0)), 4),
        "source_quality": round(sum(quality_scores) / max(1, len(quality_scores)), 4),
        "sources": len(source_dicts),
        "subagents": len(result.get("outputs") or []),
        "tokens": int(trace.get("total_tokens", 0) or 0),
        "latency_s": round(latency_s, 3),
        "gaps": len(result.get("gaps") or []),
        "partial": bool(result.get("partial")),
    }


async def run_one(entry: dict, args: argparse.Namespace) -> dict:
    if args.live:
        from palimind.config import DEFAULTS

        llm_fn, run_agent_fn = _live_runner()
        search_fn = None
        orchestrator_model = (
            args.orchestrator_model or DEFAULTS.get("chat_model") or "gemma4:e2b"
        )
        worker_model = args.worker_model or orchestrator_model
    else:
        llm_fn = _fake_llm(entry)
        run_agent_fn = _fake_run_agent(entry)
        orchestrator_model = "fake-orchestrator"
        worker_model = "fake-worker"

        async def search_fn(_query, _limit):
            return []

    config = PipelineConfig(
        max_subagents=args.max_subagents,
        max_rounds=2,
        max_tool_calls=6,
        max_tokens=200_000,
        wall_clock_timeout=args.timeout,
        agent_timeout=max(10.0, args.timeout / 2),
        max_revisions=1,
        retries=1,
        enable_clarifier=True,
        enable_verifier=True,
        parallel=3,
    )
    started = time.monotonic()
    result = await run_research_pipeline(
        entry["query"],
        ollama_url=args.ollama_url,
        orchestrator_model=orchestrator_model,
        worker_model=worker_model,
        num_subtopics=args.max_subagents,
        llm_fn=llm_fn,
        run_agent_fn=run_agent_fn,
        search_fn=search_fn,
        config=config,
    )
    return score_entry(entry, result, time.monotonic() - started)


def aggregate(rows: list[dict]) -> dict:
    keys = (
        "factual_accuracy",
        "coverage",
        "citation_accuracy",
        "source_quality",
    )
    summary: dict[str, Any] = {}
    for key in keys:
        summary[key] = round(sum(row[key] for row in rows) / max(1, len(rows)), 4)
    summary["queries"] = len(rows)
    summary["mean_tokens"] = round(sum(row["tokens"] for row in rows) / max(1, len(rows)), 1)
    summary["mean_latency_s"] = round(
        sum(row["latency_s"] for row in rows) / max(1, len(rows)), 3
    )
    summary["partial_runs"] = sum(1 for row in rows if row["partial"])
    summary["rubric_score"] = round(
        (
            summary["factual_accuracy"]
            + summary["citation_accuracy"]
            + summary["coverage"]
            + summary["source_quality"]
        )
        / 4,
        4,
    )
    return summary


async def main_async(args: argparse.Namespace) -> int:
    entries = load_golden(args.golden)
    if args.limit:
        entries = entries[: args.limit]
    rows: list[dict] = []
    for index, entry in enumerate(entries, start=1):
        try:
            row = await run_one(entry, args)
        except Exception as exc:  # noqa: BLE001 - a failed query is a data point
            row = {
                "id": entry.get("id"),
                "query": entry.get("query"),
                "complexity": entry.get("complexity"),
                "factual_accuracy": 0.0,
                "coverage": 0.0,
                "citation_accuracy": 0.0,
                "source_quality": 0.0,
                "sources": 0,
                "subagents": 0,
                "tokens": 0,
                "latency_s": 0.0,
                "gaps": 0,
                "partial": True,
                "error": str(exc),
            }
        rows.append(row)
        print(
            f"[{index}/{len(entries)}] {row['id']}: factual={row['factual_accuracy']:.2f} "
            f"cite={row['citation_accuracy']:.2f} coverage={row['coverage']:.2f} "
            f"quality={row['source_quality']:.2f} tokens={row['tokens']} "
            f"latency={row['latency_s']:.1f}s"
        )

    summary = aggregate(rows)
    report = {
        "generated_at": datetime.now(UTC).isoformat(),
        "mode": "live" if args.live else "fake",
        "golden": str(args.golden),
        "summary": summary,
        "results": rows,
    }
    out = args.out or (
        REPO_ROOT
        / "benchmarks"
        / "research"
        / f"report-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\nAggregate:")
    for key, value in summary.items():
        print(f"  {key}: {value}")
    print(f"\nReport: {out}")

    if args.fail_under and summary["rubric_score"] < args.fail_under:
        print(f"FAIL: rubric_score {summary['rubric_score']} < {args.fail_under}")
        return 1
    return 0


def main() -> int:
    args = parse_args()
    if not args.live:
        args.fake = True
    return asyncio.run(main_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
