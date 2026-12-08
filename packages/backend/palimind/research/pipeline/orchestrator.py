"""Multi-agent deep-research orchestration.

Flow: clarifier (optional) -> lead planner -> parallel structured search
subagents -> gap-driven follow-up rounds -> writer -> claim verifier/revision
loop -> source-ID citations.

The public return shape matches the previous deep-research pipeline so the
existing SSE stream and project store keep working. Everything is injectable
(``llm_fn``, ``run_agent_fn``, ``search_fn``) for offline tests and evals.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from palimind.research.pipeline.citation import finalize_citations
from palimind.research.pipeline.planning import (
    dedupe_questions,
    fallback_plan,
    follow_up_questions,
    from_legacy_plan,
    legacy_plan,
)
from palimind.research.pipeline.prompt_loader import (
    prompt_fingerprint,
    render_prompt,
)
from palimind.research.pipeline.registry import QueryLog, SourceRegistry
from palimind.research.pipeline.runtime import (
    Budget,
    call_llm,
    looks_like_llm_error,
    parse_with_repair,
)
from palimind.research.pipeline.schema import (
    findings_for_prompt,
    issues_for_prompt,
    plan_summary,
    validate_clarifier,
    validate_plan,
    validate_verdict,
)
from palimind.research.pipeline.subagent import ResearchSubagent
from palimind.research.pipeline.trace import RunTrace


@dataclass
class PipelineConfig:
    max_subagents: int = 10
    target_subagents: int = 5
    max_rounds: int = 3
    max_tool_calls: int = 12
    max_tokens: int = 250_000
    wall_clock_timeout: float = 900.0
    agent_timeout: float = 300.0
    max_revisions: int = 2
    retries: int = 2
    backoff: float = 0.8
    enable_clarifier: bool = True
    enable_verifier: bool = True
    num_ctx: int = 8192
    parallel: int = 3
    use_search_pipeline: bool = True

    @classmethod
    def from_settings(cls, *, num_subtopics: int, parallel: int = 0) -> PipelineConfig:
        from palimind import settings

        return cls(
            max_subagents=max(1, settings.DR_MAX_SUBAGENTS),
            target_subagents=max(1, num_subtopics),
            max_rounds=max(1, settings.DR_MAX_ROUNDS),
            max_tool_calls=max(1, settings.DR_MAX_TOOL_CALLS),
            max_tokens=max(0, settings.DR_MAX_TOKENS),
            wall_clock_timeout=max(0.0, settings.DR_WALL_CLOCK_TIMEOUT),
            agent_timeout=max(0.0, settings.DR_AGENT_TIMEOUT),
            max_revisions=max(0, settings.DR_MAX_REVISIONS),
            retries=max(0, settings.DR_LLM_RETRIES),
            backoff=max(0.0, settings.DR_LLM_RETRY_BACKOFF),
            enable_clarifier=bool(settings.DR_ENABLE_CLARIFIER),
            enable_verifier=bool(settings.DR_ENABLE_VERIFIER),
            num_ctx=int(settings.DR_NUM_CTX or 8192),
            parallel=max(1, parallel or settings.DR_MAX_CONCURRENCY),
            use_search_pipeline=bool(settings.SEARCH_PIPELINE),
        )


class ResearchOrchestrator:
    def __init__(
        self,
        *,
        query: str,
        ollama_url: str,
        orchestrator_model: str,
        worker_model: str,
        config: PipelineConfig,
        llm_fn: Callable[..., dict[str, Any]],
        on_progress: Callable[[dict], Awaitable[None]] | None = None,
        run_agent_fn: Callable[..., str] | None = None,
        search_fn: Callable[[str, int], Awaitable[list[dict]]] | None = None,
        root: Path | None = None,
        worker_url: str | None = None,
        memory_context: str = "",
        on_clarify: Callable[[str], Awaitable[str | None]] | None = None,
    ) -> None:
        self.query = query
        self.ollama_url = ollama_url
        self.orchestrator_model = orchestrator_model
        self.worker_model = worker_model
        self.config = config
        self.llm_fn = llm_fn
        self.on_progress = on_progress
        self.run_agent_fn = run_agent_fn
        self.search_fn = search_fn
        self.root = root
        self.worker_url = worker_url or ollama_url
        self.memory_context = memory_context
        self.on_clarify = on_clarify

        self.registry = SourceRegistry()
        self.query_log = QueryLog()
        self.trace = RunTrace()
        self.budget = Budget(
            max_tokens=config.max_tokens,
            max_tool_calls=max(1, config.max_subagents * config.max_tool_calls),
            wall_clock_seconds=config.wall_clock_timeout,
        )
        self.timings: dict[str, float] = {}
        self.assumptions: list[str] = []
        self.conflicts: list[str] = []
        self.gaps: list[str] = []
        self.outputs: list[dict] = []
        self.partial = False

    async def emit(self, event: dict) -> None:
        self.trace.event(str(event.get("type") or "event"), **event)
        if self.on_progress is not None:
            await self.on_progress(event)

    async def run(self, *, on_plan: Callable[[list[dict]], Awaitable[list[dict] | None]] | None = None) -> dict:
        started = time.monotonic()
        await self.emit(
            {
                "type": "planning",
                "text": "Deep Research — clarifying the query and planning research...",
            }
        )

        refined_query, assumptions = await self._clarify()
        self.assumptions.extend(assumptions)

        t = time.monotonic()
        plan = await self._plan(refined_query)
        self.timings["plan"] = time.monotonic() - t
        for assumption in plan.get("assumptions") or []:
            if assumption and assumption not in self.assumptions:
                self.assumptions.append(assumption)

        if on_plan is not None:
            reviewed = await on_plan(legacy_plan(plan))
            if reviewed is None:
                self.timings["total"] = time.monotonic() - started
                await self.emit({"type": "cancelled", "text": "Research cancelled by user."})
                return self._result(
                    plan=plan,
                    synthesis="",
                    cancelled=True,
                    citations=None,
                )
            plan = from_legacy_plan(
                reviewed,
                max_subagents=self.config.max_subagents,
                default_tool_budget=self.config.max_tool_calls,
            )
            await self.emit(
                {
                    "type": "planning",
                    "text": f"Plan approved — {len(plan['sub_questions'])} research agents.",
                }
            )

        await self.emit(
            {
                "type": "plan_created",
                "complexity": plan.get("complexity"),
                "sub_questions": plan.get("sub_questions", []),
                "assumptions": self.assumptions,
            }
        )
        await self.emit(
            {
                "type": "moe_plan",
                "plan": [
                    {"id": f"research-{item.get('id', index + 1)}", "label": item.get("title", "")}
                    for index, item in enumerate(plan.get("sub_questions") or [])
                ],
            }
        )

        t = time.monotonic()
        briefing, briefing_sources = await self._shared_briefing(refined_query)
        self.timings["briefing"] = time.monotonic() - t
        await self.emit(
            {
                "type": "sources_found",
                "count": len(self.registry),
                "round": 0,
            }
        )

        t = time.monotonic()
        await self._research_rounds(plan, briefing=briefing, briefing_sources=briefing_sources)
        self.timings["agents"] = time.monotonic() - t

        t = time.monotonic()
        draft = await self._write(refined_query, plan)
        self.timings["synthesis"] = time.monotonic() - t

        if self.config.enable_verifier:
            t = time.monotonic()
            draft = await self._verify_and_revise(refined_query, plan, draft)
            self.timings["verify"] = time.monotonic() - t

        synthesis, citation_payload = finalize_citations(draft, self.registry.all())
        self.timings["total"] = time.monotonic() - started
        self.trace.stage("total", self.timings["total"])
        trace_path = self.trace.persist()
        await self.emit({"type": "trace_saved", "path": trace_path} if trace_path else {"type": "trace"})
        await self.emit({"type": "complete"})

        return self._result(
            plan=plan,
            synthesis=synthesis,
            citations=citation_payload,
            partial=self.partial,
        )

    # ── phases ───────────────────────────────────────────────────────────

    async def _clarify(self) -> tuple[str, list[str]]:
        if not self.config.enable_clarifier or not self.query.strip():
            return self.query, []
        prompt = render_prompt("clarifier", query=self.query)
        result = await call_llm(
            [{"role": "user", "content": prompt}],
            self.orchestrator_model,
            self.ollama_url,
            llm_fn=self.llm_fn,
            timeout=min(60.0, max(1.0, self.budget.remaining_seconds())),
            retries=0,
            backoff=self.config.backoff,
            budget=self.budget,
            budget_key="clarifier",
            format="json",
            temperature=0.0,
            num_ctx=self.config.num_ctx,
            error_prefix="[clarifier error",
        )
        self.trace.capture_usage("clarifier", result)
        raw = str(result.get("content") or "")
        if not raw.strip() or looks_like_llm_error(raw):
            # Clarification is optional: a failed/empty call must not stall or
            # delay the run, and must not trigger a JSON-repair LLM call.
            return self.query, []
        data, errors = await parse_with_repair(
            raw,
            validate_clarifier,
            llm_fn=self.llm_fn,
            model=self.orchestrator_model,
            url=self.ollama_url,
            expected_kind="object",
            schema='{"clarify":bool,"refined_query":str,"assumptions":[...],"question":str}',
            budget=self.budget,
            timeout=60.0,
            retries=1,
        )
        if errors:
            self.trace.error("clarifier: " + "; ".join(errors))
        data = data or {"clarify": False, "refined_query": "", "assumptions": [], "question": ""}
        assumptions = list(data.get("assumptions") or [])
        if data.get("clarify") and self.on_clarify is not None:
            await self.emit(
                {
                    "type": "clarification",
                    "question": data.get("question", ""),
                    "options": [],
                }
            )
            answer = await self.on_clarify(str(data.get("question") or ""))
            if answer:
                return str(answer), assumptions
            assumptions.append(
                "Clarification was requested but unavailable; proceeding with assumptions."
            )
        if data.get("clarify") and self.on_clarify is None:
            assumptions.append(
                f"Ambiguity noted ({data.get('question', '')}); proceeding with best-effort scope."
            )
        return str(data.get("refined_query") or self.query), assumptions

    async def _plan(self, query: str) -> dict:
        prompt = render_prompt(
            "lead_researcher",
            query=query,
            assumptions="\n".join(f"- {item}" for item in self.assumptions) or "(none)",
            memory_context=self.memory_context,
            max_subagents=self.config.max_subagents,
            target_subagents=self.config.target_subagents,
            max_rounds=self.config.max_rounds,
        )
        self.trace.prompt_versions["lead_researcher"] = prompt_fingerprint("lead_researcher")
        result = await call_llm(
            [{"role": "user", "content": prompt}],
            self.orchestrator_model,
            self.ollama_url,
            llm_fn=self.llm_fn,
            timeout=min(300.0, max(1.0, self.budget.remaining_seconds())),
            retries=self.config.retries,
            backoff=self.config.backoff,
            budget=self.budget,
            budget_key="planner",
            format="json",
            temperature=0.2,
            num_ctx=self.config.num_ctx,
            error_prefix="[research-planner error",
        )
        self.trace.capture_usage("planner", result)
        plan, errors = await parse_with_repair(
            str(result.get("content") or ""),
            lambda data: validate_plan(
                data,
                max_subagents=self.config.max_subagents,
                max_rounds=self.config.max_rounds,
                default_tool_budget=self.config.max_tool_calls,
                query=query,
            ),
            llm_fn=self.llm_fn,
            model=self.orchestrator_model,
            url=self.ollama_url,
            expected_kind="object",
            schema='{"complexity":str,"effort":{...},"assumptions":[...],"sub_questions":[...]}',
            budget=self.budget,
            timeout=90.0,
            retries=1,
        )
        if errors:
            self.trace.error("planner: " + "; ".join(errors))
        if not plan or not plan.get("sub_questions"):
            plan = fallback_plan(
                query,
                min(self.config.target_subagents, self.config.max_subagents),
                self.config.max_tool_calls,
            )
            self.gaps.append("Planner failed; used a generic deterministic research plan.")
        return plan

    async def _shared_briefing(self, query: str) -> tuple[str, list[dict]]:
        await self.emit(
            {"type": "planning", "text": "Gathering a shared starter briefing for research agents..."}
        )
        await self.emit(
            {
                "type": "agent:tool_call",
                "agent_id": 0,
                "tool": "web_search",
                "args": {"query": query},
            }
        )
        self.query_log.mark(query, agent="shared-briefing")
        sources: list[dict] = []
        text = ""
        if self.search_fn is not None:
            try:
                found = await asyncio.wait_for(
                    self.search_fn(query, 6), timeout=60.0
                )
                sources = [item for item in found if isinstance(item, dict)][:6]
            except Exception as exc:  # noqa: BLE001
                self.trace.error(f"shared briefing search failed: {exc}")
        else:
            try:
                from palimind.core import web_search as web_search_mod

                try:
                    text = await asyncio.to_thread(
                        web_search_mod.perform_web_search,
                        query,
                        max_results=6,
                        fetch_content=True,
                    )
                except TypeError:
                    # Some tests/fakes expose the older two-argument signature.
                    text = await asyncio.to_thread(
                        web_search_mod.perform_web_search, query, max_results=6
                    )
            except Exception as exc:  # noqa: BLE001
                self.trace.error(f"shared briefing search failed: {exc}")
            if text:
                try:
                    from palimind.generative.citation import parse_web_sources

                    sources = [
                        {
                            "url": source.url,
                            "title": source.title,
                            "snippet": source.snippet,
                            "content": source.content,
                        }
                        for source in parse_web_sources(str(text))
                    ]
                except Exception:
                    sources = []
        for source in sources:
            self.registry.register(
                url=str(source.get("url") or ""),
                title=str(source.get("title") or ""),
                snippet=str(source.get("snippet") or ""),
                content=str(source.get("content") or ""),
                origin="shared-briefing",
            )
            self.trace.url(str(source.get("url") or ""))
        await self.emit(
            {
                "type": "agent:tool_result",
                "agent_id": 0,
                "tool": "web_search",
                "result": sources or {"summary": "No live sources returned"},
            }
        )
        briefing = text or "\n\n".join(
            f"[{self.registry.get(str(source.get('url') or ''))}]"
            for source in sources
        )
        return briefing, sources

    async def _research_rounds(
        self, plan: dict, *, briefing: str, briefing_sources: list[dict]
    ) -> None:
        subagents = ResearchSubagent(
            registry=self.registry,
            query_log=self.query_log,
            budget=self.budget,
            trace=self.trace,
            worker_model=self.worker_model,
            worker_url=self.worker_url,
            llm_fn=self.llm_fn,
            on_event=self.emit,
            run_agent_fn=self.run_agent_fn,
            search_fn=self.search_fn,
            root=self.root,
            timeout=self.config.agent_timeout,
            max_tool_calls=self.config.max_tool_calls,
            retries=self.config.retries,
            backoff=self.config.backoff,
            num_ctx=self.config.num_ctx,
            use_search_pipeline=self.config.use_search_pipeline,
        )
        questions = list(plan.get("sub_questions") or [])
        max_rounds = min(
            self.config.max_rounds,
            int((plan.get("effort") or {}).get("max_rounds") or self.config.max_rounds),
        )
        seen_questions: set[str] = set()
        total_agents = 0
        round_index = 1
        while questions and round_index <= max_rounds:
            if self.budget.expired():
                self.partial = True
                self.gaps.append("Wall-clock budget exhausted before all research rounds finished.")
                break
            allowed = max(0, self.config.max_subagents - total_agents)
            batch = dedupe_questions(questions, seen_questions)[:allowed]
            if not batch:
                break
            total_agents += len(batch)
            semaphore = asyncio.Semaphore(max(1, self.config.parallel))

            async def run_one(
                question: dict,
                *,
                _semaphore: asyncio.Semaphore = semaphore,
                _round: int = round_index,
            ) -> dict:
                async with _semaphore:
                    try:
                        return await asyncio.wait_for(
                            subagents.run(
                                question,
                                round_index=_round,
                                briefing=briefing,
                                shared_sources=briefing_sources,
                            ),
                            timeout=max(1.0, self.config.agent_timeout),
                        )
                    except TimeoutError:
                        self.partial = True
                        self.trace.error(f"agent {question.get('id')} timed out")
                        return {
                            "id": question.get("id"),
                            "subtopic_id": question.get("id"),
                            "title": question.get("title", ""),
                            "objective": question.get("objective", ""),
                            "research_question": question.get("objective", ""),
                            "findings": [],
                            "sources": [],
                            "conflicts": [],
                            "gaps": ["Research agent timed out."],
                            "queries_used": [],
                            "round": _round,
                            "error": "timeout",
                        }

            results = await asyncio.gather(*(run_one(question) for question in batch))
            self.outputs.extend(results)
            round_gaps: list[str] = []
            round_conflicts: list[str] = []
            new_findings = 0
            for result in results:
                new_findings += len(result.get("findings") or [])
                round_gaps.extend(result.get("gaps") or [])
                round_conflicts.extend(result.get("conflicts") or [])
            self.gaps.extend(round_gaps)
            self.conflicts.extend(round_conflicts)
            self.gaps = list(dict.fromkeys(self.gaps))
            self.conflicts = list(dict.fromkeys(self.conflicts))
            await self.emit(
                {
                    "type": "round_complete",
                    "round": round_index,
                    "agents": len(batch),
                    "findings": new_findings,
                    "sources": len(self.registry),
                    "gaps": self.gaps,
                }
            )
            await self.emit(
                {"type": "sources_found", "count": len(self.registry), "round": round_index}
            )

            round_index += 1
            if round_index > max_rounds:
                break
            remaining_agents = self.config.max_subagents - total_agents
            if remaining_agents <= 0 or new_findings == 0:
                break
            if not round_gaps and not round_conflicts:
                break
            questions = follow_up_questions(
                gaps=round_gaps,
                conflicts=round_conflicts,
                start_id=max(
                    (int(item.get("id") or 0) for item in plan.get("sub_questions") or []),
                    default=0,
                )
                + 1,
                remaining=min(3, remaining_agents),
                tool_budget=min(5, self.config.max_tool_calls),
            )

    async def _write(self, query: str, plan: dict, *, revision_notes: str = "") -> str:
        await self.emit({"type": "synthesizing", "text": "Writing the research report..."})
        prompt = render_prompt(
            "writer",
            query=query,
            assumptions="\n".join(f"- {item}" for item in self.assumptions) or "(none)",
            plan_summary=plan_summary(plan),
            findings_json=findings_for_prompt(self.outputs),
            source_catalog=self.registry.catalog(limit=60),
            conflicts="\n".join(f"- {item}" for item in self.conflicts) or "(none)",
            gaps="\n".join(f"- {item}" for item in self.gaps) or "(none)",
            revision_notes=revision_notes or "(none)",
        )
        self.trace.prompt_versions["writer"] = prompt_fingerprint("writer")
        result = await call_llm(
            [{"role": "user", "content": prompt}],
            self.orchestrator_model,
            self.ollama_url,
            llm_fn=self.llm_fn,
            timeout=min(600.0, max(1.0, self.budget.remaining_seconds())),
            retries=self.config.retries,
            backoff=self.config.backoff,
            budget=self.budget,
            budget_key="writer" if not revision_notes else "writer_revision",
            temperature=0.2,
            num_ctx=self.config.num_ctx,
            error_prefix="[deep-synthesis error",
        )
        self.trace.capture_usage("writer" if not revision_notes else "writer_revision", result)
        content = str(result.get("content") or "").strip()
        if not content or content.startswith("[deep-synthesis error"):
            self.trace.error("writer failed; using a transparent findings-only report")
            self.partial = True
            return self._fallback_report(query)
        return content

    async def _verify_and_revise(self, query: str, plan: dict, draft: str) -> str:
        for revision in range(self.config.max_revisions + 1):
            await self.emit(
                {
                    "type": "verifying",
                    "text": "Verifying every claim against its cited source..."
                    if revision == 0
                    else f"Re-checking the revised report (pass {revision + 1})...",
                }
            )
            prompt = render_prompt(
                "verifier",
                query=query,
                draft=draft,
                findings_json=findings_for_prompt(self.outputs),
                source_catalog=self.registry.catalog(limit=60),
                conflicts="\n".join(f"- {item}" for item in self.conflicts) or "(none)",
                gaps="\n".join(f"- {item}" for item in self.gaps) or "(none)",
            )
            self.trace.prompt_versions["verifier"] = prompt_fingerprint("verifier")
            result = await call_llm(
                [{"role": "user", "content": prompt}],
                self.orchestrator_model,
                self.ollama_url,
                llm_fn=self.llm_fn,
                timeout=min(180.0, max(1.0, self.budget.remaining_seconds())),
                retries=self.config.retries,
                backoff=self.config.backoff,
                budget=self.budget,
                budget_key=f"verifier_{revision}",
                format="json",
                temperature=0.0,
                num_predict=800,
                num_ctx=self.config.num_ctx,
                error_prefix="[deep-verify error",
            )
            self.trace.capture_usage(f"verifier_{revision}", result)
            verdict, errors = await parse_with_repair(
                str(result.get("content") or ""),
                validate_verdict,
                llm_fn=self.llm_fn,
                model=self.orchestrator_model,
                url=self.ollama_url,
                expected_kind="object",
                schema='{"verdict":"pass|revise","issues":[...],"coverage_gaps":[...]}',
                budget=self.budget,
                timeout=60.0,
                retries=1,
            )
            if errors:
                self.trace.error("verifier: " + "; ".join(errors))
            verdict = verdict or {"verdict": "pass", "issues": [], "coverage_gaps": []}
            await self.emit(
                {
                    "type": "verification_result",
                    "verdict": verdict.get("verdict"),
                    "issues": len(verdict.get("issues") or []),
                    "coverage_gaps": verdict.get("coverage_gaps") or [],
                    "pass": revision,
                }
            )
            if verdict.get("verdict") == "pass":
                return draft
            if revision >= self.config.max_revisions:
                self.partial = True
                self.gaps.append("Verifier still found issues after the revision limit.")
                return draft
            if self.budget.expired():
                self.partial = True
                return draft
            draft = await self._write(
                query,
                plan,
                revision_notes=issues_for_prompt(
                    verdict.get("issues") or [], verdict.get("coverage_gaps") or []
                ),
            )
        return draft

    # ── finalization ─────────────────────────────────────────────────────

    def _fallback_report(self, query: str) -> str:
        lines = [
            "# Research findings",
            "",
            f"The research run for **{query}** completed, but the writer model failed.",
            "Below are the verified claims gathered by the research agents.",
            "",
        ]
        for output in self.outputs:
            findings = output.get("findings") or []
            if not findings:
                continue
            lines.append(f"## {output.get('title') or 'Research area'}")
            for finding in findings:
                citation = f" [{finding['source_id']}]" if finding.get("source_id") else ""
                lines.append(
                    f"- {finding.get('claim', '')}{citation} "
                    f"({finding.get('confidence', 'low')} confidence)"
                )
            lines.append("")
        if self.gaps:
            lines.append("## Known gaps")
            lines.extend(f"- {gap}" for gap in self.gaps)
        return "\n".join(lines)

    def _result(
        self,
        *,
        plan: dict,
        synthesis: str,
        citations: dict | None,
        cancelled: bool = False,
        partial: bool = False,
    ) -> dict:
        usage = {key: dict(value) for key, value in self.trace.usage.items()}
        return {
            "cancelled": cancelled,
            "partial": partial or self.partial,
            "plan": legacy_plan(plan),
            "outputs": self.outputs,
            "synthesis": synthesis,
            "usage": usage,
            "timings": self.timings,
            "citations": citations,
            "sources": [record.to_dict() for record in self.registry.all()],
            "assumptions": self.assumptions,
            "conflicts": self.conflicts,
            "gaps": self.gaps,
            "trace": self.trace.to_dict(),
        }


async def run_research_pipeline(
    query: str,
    *,
    ollama_url: str,
    orchestrator_model: str,
    worker_model: str,
    num_subtopics: int = 5,
    on_progress: Callable[[dict], Awaitable[None]] | None = None,
    on_plan: Callable[[list[dict]], Awaitable[list[dict] | None]] | None = None,
    llm_fn: Callable[..., dict[str, Any]] | None = None,
    run_agent_fn: Callable[..., str] | None = None,
    search_fn: Callable[[str, int], Awaitable[list[dict]]] | None = None,
    root: Path | None = None,
    worker_url: str | None = None,
    short_term: list[dict] | None = None,
    mid_term_summary: str | None = None,
    long_term_episodes: list[dict] | None = None,
    config: PipelineConfig | None = None,
    on_clarify: Callable[[str], Awaitable[str | None]] | None = None,
    use_workspace_config: bool = True,
) -> dict:
    """Run the multi-agent research pipeline; returns the legacy result shape."""
    if llm_fn is None:
        from palimind.llm.mixture_of_expert.llm import llm_chat_safe

        llm_fn = llm_chat_safe

    memory_context = ""
    try:
        from palimind.memory.hierarchical import format_hierarchical_memory_context

        memory_context = format_hierarchical_memory_context(
            mid_term_summary, long_term_episodes or []
        )
    except Exception:
        memory_context = ""

    cfg = config or PipelineConfig.from_settings(num_subtopics=num_subtopics)
    if use_workspace_config and root is not None:
        try:
            from palimind.config import load_config

            workspace = load_config(root)
            if workspace.get("deep_research_max_subagents"):
                cfg.max_subagents = max(1, int(workspace["deep_research_max_subagents"]))
            if workspace.get("deep_research_max_rounds"):
                cfg.max_rounds = max(1, int(workspace["deep_research_max_rounds"]))
        except Exception:
            pass
    from palimind import settings

    orch_model = settings.DR_ORCHESTRATOR_MODEL or orchestrator_model
    work_model = settings.DR_WORKER_MODEL or worker_model

    orchestrator = ResearchOrchestrator(
        query=query,
        ollama_url=ollama_url,
        orchestrator_model=orch_model,
        worker_model=work_model,
        config=cfg,
        llm_fn=llm_fn,
        on_progress=on_progress,
        run_agent_fn=run_agent_fn,
        search_fn=search_fn,
        root=root,
        worker_url=worker_url,
        memory_context=memory_context,
        on_clarify=on_clarify,
    )
    try:
        return await orchestrator.run(on_plan=on_plan)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - degrade to a partial, honest result
        orchestrator.trace.error(f"pipeline: {exc}")
        orchestrator.partial = True
        orchestrator.gaps.append(f"Pipeline error: {exc}")
        synthesis = orchestrator._fallback_report(query)
        return orchestrator._result(
            plan={"sub_questions": []},
            synthesis=synthesis,
            citations=None,
            partial=True,
        )
