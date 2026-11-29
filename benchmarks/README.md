# Benchmarks

## Agent capability benchmark

`agent-capability-*.json` is produced by
`scripts/agent_capability_benchmark.py` (also `make agent-benchmark` and
`make agent-benchmark-live`).

Scenarios:

| ID | Category | What it measures |
|---|---|---|
| `research_citations` | research | multi-step search/fetch, source ledger, citations, checklist |
| `coding_fix` | coding | read → edit → verify, checklist, unverified-edit guard |
| `tool_recovery` | tool_use | failed call recovery and grounded answer |
| `checklist_completion` | checklist | finish open items before `FINAL_ANSWER` |
| `ui_followup_flow` | ui | checklist/tool/usage/escalation/suggestion state |

Regenerate:

```bash
make agent-benchmark
make agent-benchmark-live AGENT_BENCH_MODEL=qwen3.5:9b
make agent-benchmark-vs-grok AGENT_BENCH_MODEL=qwen3.5:9b
```

`agent-capability-vs-grok*.json` is a head-to-head report: it runs the same
scenario suite against a local model and a hosted baseline (`grok-4.7` through
the direct OpenAI-compatible OpenCode Zen endpoint by default) and records
per-scenario winners.

`routing-live*.json` proves capability-aware routing on a hard deterministic
task: routing off runs the small local model; routing auto selects the
configured `grok-4.7` frontier fallback. The combined report records model,
provider, latency and quality.

Reports include per-scenario checks, tool sequence, tool accuracy, todo state,
token usage and a `score` / `meets_target` summary. The deterministic report is
also asserted by `tests/test_agent_capability_benchmark.py`.

## Desktop benchmarks

`desktop-dogfood-*.json` and `x11-validation-*.json` are produced by the
existing desktop-use gates (`make desktop-dogfood`, `make desktop-x11-check`).
`desktop-dogfood-2026-11-09.json` is the post-reliability-pass run: 20/20,
zero screenshots, 50 snapshots.

## FlashAsk benchmark

`scripts/ask_bench.py` compares the FlashAsk fast-answer path with the
single-shot hybrid retrieval pipeline, without calling a language model. It
reports retrieval p50/p95, context tokens, instant extractive answers and
cache-hit latency.

```bash
.venv/bin/python scripts/ask_bench.py              # deterministic fixture
.venv/bin/python scripts/ask_bench.py --live       # real Ollama embeddings
.venv/bin/python scripts/ask_bench.py --space ~/Documents/Research
.venv/bin/python scripts/ask_bench.py --copies 50  # 300-document corpus
```

The default mode uses hash embeddings as a plumbing/regression check. Use
`--live` for meaningful latency numbers.

### Reference runs (2026-11-29)

| Mode | Docs | Baseline p50 | Flash cold p50 | Flash warm p50 | Cache p50 | Context tokens | Instant | FTS early |
|---|---|---|---|---|---|---|---|---|
| live bge-m3 | 60 | 73.4 ms | 2.0 ms | 1.2 ms | 0.1 ms | 516 → 329 | 7/10 | 6/10 |
| fake hash | 300 | 8.5 ms | 2.4 ms | 2.2 ms | 0.1 ms | 259 → 327 | 7/10 | 6/10 |

Cold includes the query embedding; warm reuses it for both pipelines. FTS
early answers are factual lookups resolved before any embedding request, so
they skip both the vector lane and the model.

### End-to-end Ask benchmark

`scripts/ask_e2e_bench.py` runs the real pipelines against a local model and
measures time-to-first-token and total answer time (make target: `ask-e2e`,
`ASK_MODEL=...`). It pre-warms the model and shares the query embedding between
the two pipelines.

Latest run (`gemma4:e2b`, 15-document fixture, 8 queries):

| Metric | Ask → Fast | Baseline Ask | Speedup |
|---|---|---|---|
| TTFT p50 | 3.9 ms | 5017.4 ms | 1286.5x |
| TTFT p95 | 371.0 ms | 20895.1 ms | — |
| Total p50 | 4.0 ms | 5475.7 ms | 1368.9x |
| Instant answers | 5/8 | — | — |
| FTS early answers | 5/8 | — | — |
| Stage p50 | fts 1.1 ms · embed 0 · vector 0 · compress 0.1 | — | — |

The run also records speculative restarts. On this tiny fixture Fast already
covers every source, so Deep is correctly not used; the restart path is
covered by `tests/test_flash_ask.py::test_speculative_restart_uses_deep_context`.
