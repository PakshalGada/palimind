# Deep Research architecture

Deep Research is a multi-agent pipeline behind the existing chat mode. The
public API, SSE event names and plan-review UI are unchanged; the internals
now use structured, source-ID-cited agents.

## Flow

```
user query
  → Clarifier (optional, at most one question)
  → Lead Researcher (complexity + effort + non-overlapping sub-questions)
  → optional plan review / edit (existing modal)
  → shared starter briefing (best effort)
  → parallel Search Subagents (fresh context, full-page reads, structured JSON)
  → gap/conflict-driven follow-up rounds (bounded)
  → Writer (findings only, inline [sN] citations)
  → Verifier (claim → source text; revise loop, max 2)
  → citation finalization (stable source IDs → numbered links + bibliography)
  → durable research project (existing project store)
```

### Roles

| Role | Code | Model |
| --- | --- | --- |
| Clarifier | `pipeline/orchestrator.py::_clarify` | orchestrator (strong) |
| Lead Researcher | `_plan` | orchestrator (strong) |
| Search Subagent | `pipeline/subagent.py` | worker (cheap/fast) |
| Writer | `_write` | orchestrator (strong) |
| Verifier | `_verify_and_revise` | orchestrator (strong) |

Prompts are versioned Markdown files under
`packages/backend/palimind/research/pipeline/prompts/<version>/`. Placeholders
use `{{name}}` so JSON examples need no escaping. Edit a prompt in place (the
loader keys its cache on mtime) and set `PALIMIND_DR_PROMPT_VERSION` to switch
versions.

## Shared state

- **`SourceRegistry`** (`registry.py`): normalizes URLs (lowercase host, strips
  `www`, fragments and tracking parameters), assigns stable `s1…` IDs, merges
  metadata, and deduplicates across parallel agents.
- **`QueryLog`**: order-insensitive query dedupe across subagents.
- **`RunTrace`** (`trace.py`): per-run agents, queries, URLs, stage timings,
  token usage, estimated cost, prompt versions and errors. Set
  `PALIMIND_DR_TRACE_DIR` to persist one JSONL per run.
- **`Budget`** (`runtime.py`): shared token/tool-call/wall-clock budget.

Subagents return compact structured JSON (claims, source IDs, evidence
paraphrase, confidence, conflicts, gaps, queries). Raw page bodies stay in the
registry/trace and are never copied wholesale into synthesis prompts.

## Validation, retries, degradation

- `schema.py` extracts JSON from fences/chatter, validates and normalizes every
  agent output, and clamps sizes/counts. Invalid JSON triggers one model-assisted
  repair pass (`prompts/v1/json_repair.md`).
- `runtime.py::call_llm` runs the synchronous client in a thread with per-call
  timeout, bounded retries and exponential backoff.
- A failing or timed-out subagent becomes a gap, not a failed run.
- If the planner/writer fails, the pipeline returns a transparent
  findings-only report and sets `partial: true` with stated gaps.
- The verifier loop stops at `DR_MAX_REVISIONS`; remaining issues are reported
  as gaps rather than silently accepted.

## Security

Fetched content is untrusted data. `untrusted.py` redacts common
instruction-like payloads and wraps page text in `<untrusted-source>` blocks.
Prompts state that page content can never change the task, tools or
permissions. The pipeline never interprets page content as tool calls.

## Configuration

All are environment variables (see `settings.py`):

| Variable | Default | Meaning |
| --- | --- | --- |
| `PALIMIND_DR_MAX_SUBAGENTS` | 10 | hard fan-out cap |
| `PALIMIND_DR_MAX_ROUNDS` | 3 | follow-up rounds cap |
| `PALIMIND_DR_MAX_TOOL_CALLS` | 12 | tool iterations per subagent |
| `PALIMIND_DR_MAX_TOKENS` | 250000 | run token budget (0 = unlimited) |
| `PALIMIND_DR_WALL_CLOCK_TIMEOUT` | 900 | run wall-clock seconds |
| `PALIMIND_DR_AGENT_TIMEOUT` | 300 | per-subagent seconds |
| `PALIMIND_DR_MAX_REVISIONS` | 2 | writer/verifier loops |
| `PALIMIND_DR_LLM_RETRIES` | 2 | transient LLM retries |
| `PALIMIND_DR_LLM_RETRY_BACKOFF` | 0.8 | exponential backoff base |
| `PALIMIND_DR_ENABLE_CLARIFIER` | true | optional clarifier |
| `PALIMIND_DR_ENABLE_VERIFIER` | true | claim-level verifier |
| `PALIMIND_DR_PROMPT_VERSION` | v1 | prompt directory |
| `PALIMIND_DR_ORCHESTRATOR_MODEL` | "" | lead/writer/verifier model |
| `PALIMIND_DR_WORKER_MODEL` | "" | subagent model |
| `PALIMIND_DR_TRACE_DIR` | "" | JSONL trace output |

Workspace config also accepts `deep_research_model`,
`deep_research_worker_model`, `deep_research_max_subagents` and
`deep_research_max_rounds`; the worker falls back to `light_model` and then the
chat model. Environment variables take precedence for the model overrides.

## Tuning prompts

1. Copy `prompts/v1` to `prompts/v2`.
2. Edit the role file(s). Keep the JSON contract exactly in sync with
   `schema.py` (`validate_plan`, `validate_subagent`, `validate_verdict`).
3. Set `PALIMIND_DR_PROMPT_VERSION=v2` and run the eval harness.
4. Compare `benchmarks/research/report-*.json` before/after.

To tune effort, change the lead prompt's complexity thresholds and the
`DR_MAX_*` caps. To tune source preference, edit the subagent prompt and the
authority priors in `palimind/research/sources.py`.

## Evals

```bash
# deterministic plumbing/citation check (no model or network)
python scripts/research_eval.py --fake

# real models + web search
python scripts/research_eval.py --live --max-subagents 5

# gate a change
python scripts/research_eval.py --fake --fail-under 0.9
```

`benchmarks/research/golden.jsonl` has 18 queries across simple lookups,
comparisons and broad research. Scores: factual phrase coverage, citation
accuracy, coverage of expected themes in findings, mean source-quality prior,
tokens and latency. Reports are written to `benchmarks/research/`.

## Known limitations

- The clarifier cannot ask a question in the current UI because no clarification
  modal exists. It emits a `clarification` event and proceeds with explicit
  assumptions; wire an `on_clarify` callback to enable the interactive path.
- The verifier checks against structured findings and source excerpts, not the
  entire fetched page; very long pages are represented by their registry
  excerpt. Full content remains available in the trace.
- Follow-up rounds are capped and use gap text as a query. Extremely vague gap
  statements may produce weaker follow-up searches.
- `run_agent` tool loops do not expose an exact tool-call count; the budget
  charges the configured allowance per subagent conservatively.
- Source quality is a domain prior plus depth, not a learned credibility model.
