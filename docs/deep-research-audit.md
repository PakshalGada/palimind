# Deep Research audit and upgrade

Date: 2026-12-08

## Scope

Audited the existing Deep Research mode before changing it:

- `packages/backend/palimind/llm/stream.py::deep_research_mode_stream`
- `packages/backend/palimind/llm/deep_research/pipeline.py`
- `packages/backend/palimind/llm/mixture_of_expert/agents.py` (`run_agent`)
- `packages/backend/palimind/core/search_pipeline.py`
- `packages/backend/palimind/generative/citation.py`
- `packages/backend/palimind/research/{sources,plan_registry,project_store}.py`
- `packages/frontend/src/app/activity/modes/DeepResearchMode.tsx`
- `packages/frontend/src/features/agents/ResearchPlanModal.tsx`

## Existing flow

1. `deep_research_mode_stream` creates a progress queue and starts
   `run_deep_research_pipeline`.
2. Planner LLM produces `DR_NUM_SUBTOPICS` sub-topics (default 5).
3. The run pauses for the plan-review modal (`research_plan` SSE event).
4. One shared web briefing is gathered.
5. N `run_agent` workers run in parallel with `web_search` / `fetch_url`.
6. The orchestrator LLM synthesizes a long report from free-form worker prose.
7. An optional light-model critique can refine the report once.
8. Citations are attached after the fact by lexical overlap
   (`finalize_citations`).
9. The run is persisted as a research project.

## Weaknesses (ranked by impact)

| # | Severity | Finding | Evidence / impact |
| --- | --- | --- | --- |
| 1 | High | Fixed research count, single research round, no gap-driven follow-up. | `DR_NUM_SUBTOPICS` fixed at planning; no loop after workers return. Weak or contradictory sub-topics are never investigated again. |
| 2 | High | Workers return free-form prose, not structured claims. | `run_agent` returns text; synthesis receives 500-1000 word summaries. Claims cannot be validated or traced to a source. |
| 3 | High | Citations are post-hoc lexical matches. | `finalize_citations` / `attach_citations` compare tokens after writing. A sentence can be cited to a page the writer never used. |
| 4 | High | Verifier checks prose against prose, not claims against source text. | `build_deep_verify_prompt` receives worker prose; one revision only; no schema. |
| 5 | Medium | No global URL/query dedupe across agents. | Shared collector list and no query log; parallel workers commonly repeat searches and sources. |
| 6 | Medium | No token/wall-clock/tool budget or partial-result contract. | Only stream-level cancellation; one hung worker can hold the run. |
| 7 | Medium | Ad-hoc JSON salvage. | Planner/verifier parsing used bespoke bracket repair with no schema validation. |
| 8 | Medium | No prompt-injection boundary. | Fetched page content entered prompts as ordinary text. |
| 9 | Low | Observability limited to printed timings. | No per-agent/query/URL/token/cost trace. |
| 10 | Low | No research-quality eval harness. | No before/after comparison, no regression gate. |

## What was preserved

- `run_deep_research_pipeline` signature and result shape.
- SSE event names consumed by the UI (`reasoning`, `agent_progress`,
  `agent_thinking`, `research_plan`, `token`, `citation_map`,
  `research_project`).
- Plan review/edit modal and REST approve/cancel endpoints.
- Research project persistence and knowledge-space auto-save.
- Parallel worker execution and per-worker failure isolation.
- Source authority scoring and URL dedupe helpers.

## What changed

- New `palimind/research/pipeline/` package:
  - `orchestrator.py` — clarifier, lead planner, parallel rounds, writer,
    verifier, budgets.
  - `subagent.py` — fresh-context structured research workers (agent-tool mode
    and controlled search mode).
  - `registry.py` — normalized URL dedupe, stable `s1…` IDs, query log.
  - `schema.py` — JSON extraction, schema validation/normalization.
  - `runtime.py` — retries/backoff, per-call timeout, token/tool/wall-clock
    budgets, JSON repair.
  - `untrusted.py` — prompt-injection redaction and untrusted-source wrapping.
  - `trace.py` — per-run observability and optional JSONL persistence.
  - `planning.py`, `citation.py`, `prompt_loader.py`.
  - `prompts/v1/*.md` — versioned role prompts.
- `deep_research/pipeline.py` is now a thin compatibility wrapper.
- `chat_stream.py` resolves a separate cheaper worker model.
- `settings.py` adds configurable caps, budgets, retries, prompts and models.
- `project_store.py` saves structured claims instead of raw worker JSON.
- `scripts/research_eval.py` + `benchmarks/research/golden.jsonl` add an
  offline/live eval harness.
- `docs/deep-research.md` documents the flow, config and prompt tuning.

## Trade-offs

- One extra clarifier LLM call per run. It is skippable with
  `PALIMIND_DR_ENABLE_CLARIFIER=false` and does not block without a UI callback.
- Structured JSON extraction can fail; the pipeline repairs once, then falls
  back to transparent low-confidence claims or a stated gap.
- The verifier uses registry excerpts, not entire pages, to stay within context
  limits.
- `run_agent` thread timeouts are cooperative: the model/tool loop is signalled
  but a Python thread cannot be force-killed.
- Source quality remains a domain prior plus content depth, not a learned
  credibility model.

## Validation

- Full backend suite: `1251 passed, 2 skipped` (`pytest -m "not integration"`).
- New tests: source dedupe, query dedupe, schema validation, prompt-injection
  redaction, end-to-end orchestration, verifier revision loop, controlled
  subagent mode, budget degradation.
- Offline eval: `python scripts/research_eval.py --fake --fail-under 0.9`
  passes across 18 queries.
