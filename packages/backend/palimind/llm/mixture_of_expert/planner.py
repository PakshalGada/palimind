from __future__ import annotations

import json
import re
from typing import Any

AGENT_DESCRIPTIONS = [
    "Researcher - searches the web and gathers information from online sources",
    "Analyst - reads and analyzes local files, performs data analysis",
    "Engineer - writes code, creates files, and performs technical implementations",
    "Reviewer - reviews outputs, checks for quality and correctness",
]


def _clip(text: str, limit: int, *, label: str = "content") -> str:
    """Keep a useful head and tail when a prompt section is too large."""
    text = str(text or "").strip()
    if limit <= 0 or len(text) <= limit:
        return text
    marker = f"\n\n… [{len(text) - limit} characters of {label} elided] …\n\n"
    budget = max(0, limit - len(marker))
    head = int(budget * 0.7)
    tail = max(0, budget - head)
    return f"{text[:head]}{marker}{text[-tail:] if tail else ''}"


def _is_agent_failure(text: str) -> bool:
    """True for the error/empty placeholders the agent runtime returns."""
    value = str(text or "").strip().lower()
    if not value:
        return True
    return value.startswith("[agent ") and (
        " error:" in value or "timed out" in value or "cancelled" in value
    )


def _outputs_section(agent_outputs: list[dict[str, Any]]) -> str:
    """Build a budgeted synthesis/verify section from expert outputs."""
    from palimind.settings import MOE_EXPERT_OUTPUT_CHARS, MOE_SYNTHESIS_INPUT_CHARS

    outputs_section = ""
    usable = [ao for ao in agent_outputs if not _is_agent_failure(ao.get("output", ""))]
    per_expert = max(
        1200,
        min(
            int(MOE_EXPERT_OUTPUT_CHARS or 4000),
            max(1200, int(MOE_SYNTHESIS_INPUT_CHARS or 12000) // max(1, len(usable))),
        ),
    )
    for ao in agent_outputs:
        output = str(ao.get("output", "") or "").strip()
        label = ao.get("label") or f"Agent {ao.get('agent_id', '?')}"
        if _is_agent_failure(output):
            outputs_section += (
                f"\n--- Agent {ao.get('agent_id')} ({label}) ---\n"
                "[This expert did not produce a usable answer. Do not invent its findings.]\n"
            )
            continue
        outputs_section += (
            f"\n--- Agent {ao.get('agent_id')} ({label}) ---\n"
            f"{_clip(output, per_expert, label='expert output')}\n"
        )
    return _clip(
        outputs_section,
        int(MOE_SYNTHESIS_INPUT_CHARS or 12000),
        label="expert outputs",
    )


def build_planner_prompt(
    user_query: str,
    agent_count: int = 4,
    memory_context: str = "",
    route_hints: dict[str, Any] | None = None,
    history_context: str = "",
    attachment_context: str = "",
) -> str:
    memory_section = ""
    if memory_context and memory_context.strip():
        memory_section = f"\n\nConversation Memory Context:\n{memory_context.strip()}\n"

    history_section = ""
    if history_context and history_context.strip():
        history_section = (
            "\nRecent Conversation (resolve references in the query with this; "
            "do not repeat it verbatim in the final answer):\n"
            f"{history_context.strip()}\n"
        )

    attachment_section = ""
    if attachment_context and attachment_context.strip():
        attachment_section = (
            "\nAttached / selected content (already available to the experts — "
            "use it directly, never ask the user to re-upload it):\n"
            f"{attachment_context.strip()}\n"
        )

    hints_section = ""
    if route_hints:
        hints = []
        if route_hints.get("needs_web"):
            hints.append(
                "- Include ONE 'Researcher (Web Search)' agent with the web_search tool "
                "to gather live, up-to-date information."
            )
        if route_hints.get("needs_docs"):
            hints.append(
                "- Include an agent with the document_search tool to consult the "
                "user's indexed workspace documents."
            )
        if route_hints.get("needs_memory"):
            hints.append(
                "- Include an agent with the memory_search tool if past conversations would help."
            )
        if route_hints.get("needs_code"):
            hints.append("- Include a coding agent with run_python and write_file tools.")
        if route_hints.get("has_attachments"):
            hints.append(
                "- Attachments are already included below. Give one expert the task of "
                "reading the attachment content and extracting what the query needs."
            )
        if hints:
            hints_section = (
                "\nRouting hints (a pre-router analyzed the query):\n" + "\n".join(hints) + "\n"
            )
        if route_hints.get("simple"):
            hints_section += (
                "\nNOTE: this query is simple — assign focused, lightweight tasks "
                "rather than broad research.\n"
            )

    return f"""You are a master planning orchestrator for a Mixture-of-Experts AI system.
Your job is to analyze the user's query and decide how many specialized worker agents it actually needs.

The user's query is:
"{user_query}"
{memory_section}{history_section}{attachment_section}{hints_section}
Instructions:
1. Decide how many experts are genuinely needed, from 1 to {agent_count}.
   Use ONE expert when a single specialist can answer completely. Add more only when
   there are genuinely distinct aspects (e.g. research + code + document review).
   Do not pad the plan to {agent_count}.
2. Each expert must own a distinct aspect. Do not assign two experts the same job.
3. Do not create a "reviewer", "critic", "synthesizer" or "final reviewer" expert.
   The orchestrator synthesizes and verifies the final answer after the experts finish.
4. Only assign web_search when live/current information is needed.
5. Assign document_search only when the query is about the user's own indexed
   documents or selected workspace files.
6. Use the recent conversation and attachments to resolve follow-up questions.

Available tools: web_search, fetch_url, document_search, memory_search, read_file, write_file, list_files, run_python, summarize

Return ONLY a valid JSON array of 1 to {agent_count} objects with these exact fields:
- "agent_id": integer (1 to {agent_count}),
- "label": string (the custom descriptive role/title created by you, e.g. "Code Architect"),
- "task": string (specific detailed prompt/instructions for what this agent must work on),
- "tools": list of tool names from the available tools above,
- "context": string (any additional query context)

Example (3 experts for a mixed research + implementation question):
[
  {{"agent_id": 1, "label": "Researcher (Web Search)", "task": "Search the web for ...", "tools": ["web_search", "fetch_url"], "context": ""}},
  {{"agent_id": 2, "label": "Code Architect", "task": "Design the technical structure for ...", "tools": ["write_file", "run_python"], "context": ""}},
  {{"agent_id": 3, "label": "Logic Evaluator", "task": "Verify mathematical and logical constraints ...", "tools": ["run_python"], "context": ""}}
]

Return ONLY the raw JSON array."""


def build_agent_prompt(
    agent_id: int,
    sub_task: dict[str, Any],
    worker_model: str,
    briefing: str = "",
    history_context: str = "",
    attachment_context: str = "",
) -> str:
    agent_label = sub_task.get("label") or f"Agent {agent_id}"
    tools = sub_task.get("tools", [])

    web_search_instruction = ""
    if "web_search" in tools:
        web_search_instruction = "\nIMPORTANT: You have web research tools. Use them when the shared briefing above or your task needs newer or deeper information than is already provided.\n"

    doc_search_instruction = ""
    if "document_search" in tools:
        doc_search_instruction = "\nYou have access to the user's indexed workspace documents via document_search. Use it when the task references the user's files or knowledge base.\n"

    briefing_section = ""
    if briefing and briefing.strip():
        briefing_section = (
            "\n\nSHARED WEB BRIEFING (already gathered by the orchestrator — do not "
            f"repeat the same searches):\n{briefing.strip()}\n"
        )

    history_section = ""
    if history_context and history_context.strip():
        history_section = (
            "\n\nRECENT CONVERSATION (use it to resolve references such as "
            f'"the second one"; do not repeat it verbatim):\n{history_context.strip()}\n'
        )

    attachment_section = ""
    if attachment_context and attachment_context.strip():
        attachment_section = (
            "\n\nATTACHED / SELECTED CONTENT (already extracted; use it directly):\n"
            f"{attachment_context.strip()}\n"
        )

    return f"""You are Agent {agent_id} ({agent_label}). You are running with model ({worker_model}).

Your assigned task from Orchestrator:
{sub_task.get("task", "")}

Context: {sub_task.get("context", "")}
{history_section}{attachment_section}

Available tools: {", ".join(tools) if tools else "(none — reason directly)"}
{briefing_section}{web_search_instruction}{doc_search_instruction}
Think step by step to complete your task using your tools.
When using a tool (if native tool calls are unavailable):
  TOOL: tool_name
  ARGS: key1=value1, key2=value2
(ARGS may also be a one-line JSON object.)

When done, output your final result using:
  FINAL_ANSWER:
  <your complete output here>"""


def build_synthesis_prompt(
    user_query: str,
    agent_outputs: list[dict[str, Any]],
    memory_context: str = "",
    history_context: str = "",
    attachment_context: str = "",
) -> str:
    outputs_section = _outputs_section(agent_outputs)

    memory_section = ""
    if memory_context and memory_context.strip():
        memory_section = f"\n\nConversation Memory Context:\n{memory_context.strip()}\n"

    history_section = ""
    if history_context and history_context.strip():
        history_section = (
            "\n\nRecent Conversation (the user's latest message may refer back to it):\n"
            f"{history_context.strip()}\n"
        )

    attachment_section = ""
    if attachment_context and attachment_context.strip():
        attachment_section = (
            "\n\nAttached / selected content available to the experts:\n"
            f"{attachment_context.strip()}\n"
        )

    return f"""You are the orchestrator. The user asked:
"{user_query}"
{memory_section}{history_section}{attachment_section}
Your expert agents produced the following results:
{outputs_section}

Synthesize these results into a single, cohesive, well-structured final answer.
Combine information, resolve any conflicts, and present a clear response to the user.
Be thorough and attribute facts to their source. If an expert did not complete,
do not invent what it would have found; cover that gap explicitly and briefly.

Citations: when a claim comes from a specific agent, reference it inline as
[Agent N] (using the agent's number). When a claim comes from memory context,
mark it as [memory]. Never invent citations — if you are unsure where a fact
came from, leave it uncited. If agents contradict each other, say which version
you adopted and why."""


def build_verify_prompt(
    user_query: str,
    synthesis: str,
    agent_outputs: list[dict[str, Any]],
    history_context: str = "",
) -> str:
    outputs_section = _outputs_section(agent_outputs)
    history_section = ""
    if history_context and history_context.strip():
        history_section = (
            f"\n\nRecent conversation for reference resolution:\n{history_context.strip()}\n"
        )
    return f"""You are a strict quality reviewer. The user asked:
"{user_query}"
{history_section}
A draft final answer was synthesized from several expert agents:

--- Draft Final Answer ---
{synthesis}
--- End Draft ---

The expert agent outputs used to build it:
{outputs_section}

Review the draft for:
1. Did it actually answer the user's question? (missing_scope)
2. Did it ignore important facts or agent outputs? (missing_facts)
3. Do any claims contradict the agent outputs, or do agents contradict each other? (conflicts)
4. Are the inline citations supported by the outputs? (unsupported_citations)
5. Any specific improvements? (suggestions)

Respond with ONLY a JSON object:
{{
  "answers_query": true,
  "missing_scope": "",
  "missing_facts": "",
  "conflicts": "",
  "unsupported_citations": "",
  "suggestions": ""
}}"""


def parse_plan(text: str, num_workers: int = 4) -> list[dict[str, Any]]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        cleaned = "\n".join(lines[1:-1])
    parsed = None
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        # Locate a JSON array anywhere in the response (greedy); if the
        # response is truncated mid-array, try closing it.
        start = cleaned.find("[")
        if start != -1:
            inner = cleaned[start:]
            while inner:
                try:
                    parsed = json.loads(inner)
                    break
                except json.JSONDecodeError:
                    if inner.rstrip().endswith("]"):
                        cut = inner.rfind("]")
                        if cut <= 0:
                            break
                        inner = inner[:cut]
                    else:
                        # Unterminated array — append the closing bracket
                        closed = inner.rstrip().rstrip(",") + "]"
                        try:
                            parsed = json.loads(closed)
                            break
                        except json.JSONDecodeError:
                            cut = inner.rfind("}")
                            if cut <= 0:
                                break
                            inner = inner[: cut + 1] + "]"
    if parsed is None:
        return []
    return normalize_plan(parsed, num_workers)


def normalize_plan(
    plan: Any, num_workers: int, valid_tools: set[str] | None = None
) -> list[dict[str, Any]]:
    """Validate and normalize a parsed plan into a safe, well-formed list."""
    if valid_tools is None:
        from palimind.llm.mixture_of_expert.tools import get_tool_names

        valid_tools = set(get_tool_names())

    if not isinstance(plan, list) or not plan:
        return []

    normalized: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    seen_tasks: set[str] = set()
    for item in plan:
        if not isinstance(item, dict):
            continue
        try:
            agent_id = int(item.get("agent_id", len(normalized) + 1))
        except (TypeError, ValueError):
            agent_id = len(normalized) + 1
        while agent_id in seen_ids:
            agent_id += 1

        task = str(item.get("task", "")).strip()
        # The planner is asked for distinct aspects; enforce it here so a lazy
        # plan cannot spend two workers on the same job.
        task_key = re.sub(r"[^a-z0-9]+", " ", task.lower()).strip()
        if task_key and task_key in seen_tasks:
            continue
        if task_key:
            seen_tasks.add(task_key)

        seen_ids.add(agent_id)
        label = str(item.get("label", "")).strip() or f"Agent {agent_id}"
        tools_raw = item.get("tools", [])
        if not isinstance(tools_raw, list):
            tools_raw = [tools_raw]
        tools = [str(t) for t in tools_raw if str(t) in valid_tools]

        normalized.append(
            {
                "agent_id": agent_id,
                "label": label[:80],
                "task": task[:2000],
                "tools": tools,
                "context": str(item.get("context", "")).strip()[:2000],
            }
        )
        if len(normalized) >= num_workers:
            break
    return normalized


def parse_agent_output(text: str) -> str:
    marker = "FINAL_ANSWER:"
    idx = text.find(marker)
    if idx != -1:
        return text[idx + len(marker) :].strip()
    return text.strip()


def parse_tool_call(text: str) -> tuple[str | None, dict[str, Any] | None]:
    tool_match = re.search(r"TOOL:\s*(\w+)", text)
    if not tool_match:
        return None, None
    tool_name = tool_match.group(1)
    args_match = re.search(r"ARGS:\s*(.+)", text)
    args: dict[str, Any] = {}
    if args_match:
        raw_args = args_match.group(1).strip()
        # JSON object form: {"key": "value", ...}
        if raw_args.startswith("{"):
            try:
                parsed = json.loads(raw_args)
                if isinstance(parsed, dict):
                    return tool_name, parsed
            except json.JSONDecodeError:
                pass
        # key=value, key=value form
        for pair in raw_args.split(","):
            if "=" in pair:
                k, v = pair.split("=", 1)
                args[k.strip()] = v.strip()
    return tool_name, args if args else None
