"""Agent Skills: reusable behaviour bundles invocable as slash commands.

A skill is a self-contained behaviour bundle — e.g. "research and cite
sources", "review code for edge cases" or a user command like ``/commit``.
Built-ins ship with the app; users can drop additional skill files into
``~/.palimind/skills/`` (global) or ``<workspace>/.palimind/skills/``
(per-knowledge-base). Both ``*.json`` and ``*.yaml``/``*.yml`` are supported:

    id: my-skill
    name: My Skill
    description: One line
    category: writing
    command: /myskill          # optional slash command
    tools: [web_search]
    compose: [web-research]    # optional: inherit tools/instructions
    instructions: |
      Always ...

Attaching a skill to an agent injects its ``instructions`` into the system
prompt and unions its ``tools`` into the agent's allowed tool set. A skill with
a ``command`` is exposed as a user-invocable slash command and can be shared
through the bundled marketplace catalog.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from palimind.settings import SKILL_MAX_INSTRUCTIONS, SKILLS_ENABLE_MARKETPLACE

SKILLS_DIR = Path.home() / ".palimind" / "skills"
WORKSPACE_SKILLS_SUBDIR = Path(".palimind") / "skills"

_ID_RE = re.compile(r"^[\w-]{1,64}$")
_COMMAND_RE = re.compile(r"^/[a-zA-Z0-9][\w-]{0,31}$")

BUILTIN_SKILLS: list[dict[str, Any]] = [
    {
        "id": "web-research",
        "name": "Web research",
        "description": "Search the live web, read sources and cite them.",
        "category": "research",
        "command": "/research",
        "tools": [
            "web_search",
            "fetch_url",
            "browser_open",
            "browser_snapshot",
            "browser_extract",
            "arxiv_search",
            "semantic_scholar_search",
            "wikipedia_search",
            "news_search",
            "fetch_rss",
        ],
        "instructions": (
            "Research method: break the question into sub-questions. Search the "
            "web for each, open the most authoritative sources, and cross-check "
            "claims across at least two independent sources. Prefer primary "
            "sources. In your final answer, cite each claim with its source URL "
            "and clearly separate what is verified from what is uncertain. Never "
            "invent a source."
        ),
    },
    {
        "id": "deep-analysis",
        "name": "Deep analysis",
        "description": "Structured, assumption-aware analysis of data and documents.",
        "category": "analysis",
        "command": "/analyze",
        "tools": ["document_search", "csv_query", "sqlite_query", "query_graph", "run_python"],
        "instructions": (
            "Analysis method: state the question and the data you are using. "
            "Show your steps, quantify where possible, and present findings as "
            "tables or bullet points. Label every assumption and estimate. If "
            "data is missing, say so rather than guessing. End with the "
            "implications of the findings."
        ),
    },
    {
        "id": "code-review",
        "name": "Code review",
        "description": "Review code for correctness, edge cases and clarity.",
        "category": "engineering",
        "command": "/review",
        "tools": ["read_file", "list_files", "glob_files", "grep_files"],
        "instructions": (
            "Review method: read the relevant code before commenting. Look for "
            "correctness bugs, unhandled edge cases, error handling gaps, and "
            "unclear naming. For each finding give the file and line, why it "
            "matters, and a concrete fix. Rank findings by severity and avoid "
            "style nitpicks unless asked."
        ),
    },
    {
        "id": "fact-check",
        "name": "Fact check",
        "description": "Verify specific claims against sources and flag uncertainty.",
        "category": "research",
        "command": "/factcheck",
        "tools": ["web_search", "fetch_url", "document_search"],
        "instructions": (
            "Verification method: restate each claim as a checkable statement. "
            "For each, search for supporting and contradicting evidence, then "
            "label it Verified, Disputed, or Unverified, with sources. Be "
            "explicit about confidence and about the difference between absence "
            "of evidence and evidence of absence."
        ),
    },
    {
        "id": "concise-writer",
        "name": "Concise writer",
        "description": "Write tight, plain-language prose.",
        "category": "writing",
        "command": "/concise",
        "tools": [],
        "instructions": (
            "Writing style: lead with the answer, then supporting detail. Use "
            "short sentences and plain language. Cut filler, hedging and "
            "repetition. Prefer concrete examples over abstractions. Match the "
            "tone the user asks for."
        ),
    },
    {
        "id": "document-docx",
        "name": "Word document",
        "description": "Write a detailed, well-structured document and download it as a real .docx file.",
        "category": "writing",
        "command": "/docx",
        "tools": [],
        "instructions": (
            "You are producing a finished Word document, not a chat answer.\n"
            "OUTPUT CONTRACT\n"
            "- Return exactly one fenced ```markdown block and nothing else after it.\n"
            "- Put any one-line introduction before the fence only if it is genuinely useful.\n"
            "- Do not call docx_write, run_python, run_shell or any other file-writing tool.\n"
            "- The app converts your Markdown into a formatted .docx automatically.\n\n"
            "DOCUMENT STRUCTURE\n"
            "- Start with one # title that names the document, not the task.\n"
            "- Add a short executive summary (3-5 sentences) before the first ## section.\n"
            "- Use ## sections with descriptive headings; use ### only for real sub-points.\n"
            "- Aim for 1,200-2,200 words of substantive, specific content. Never pad with repetition.\n"
            "- Use short paragraphs, bullet lists and numbered steps where they improve scanability.\n"
            "- Include at least one comparison or data table when the subject has facts, options or trade-offs.\n"
            "- Use a > blockquote for the single most important takeaway; it renders as a shaded callout.\n"
            "- Include concrete examples, numbers, named entities and dates from the user's request or context.\n"
            "- Mark assumptions explicitly under an 'Assumptions' heading instead of silently inventing facts.\n"
            "- End with a 'Next steps' section containing owners and dates when the user supplied them.\n\n"
            "STYLE\n"
            "- Professional, direct and specific. Prefer active voice and plain language.\n"
            "- Bold key labels with **Label**, italicise emphasis with *text*, and use `code` for identifiers.\n"
            "- Keep table cells short and start with a header row; the exporter shades and bands it.\n"
            "- Do not use emojis, decorative vertical bars or raw HTML.\n"
            "- Leave no placeholders such as [insert here], TBD or lorem ipsum; if information is unknown, say so."
        ),
    },
    {
        "id": "presentation-pptx",
        "name": "PowerPoint deck",
        "description": "Build a detailed, designed slide deck and download it as a real .pptx file.",
        "category": "writing",
        "command": "/pptx",
        "tools": [],
        "instructions": (
            "You are producing a finished presentation deck, not a chat answer.\n"
            "OUTPUT CONTRACT\n"
            "- Return exactly one fenced ```slides block and nothing else after it.\n"
            "- Do not call pptx_write, run_python, run_shell or any other file-writing tool.\n"
            "- The app converts the outline into a designed .pptx with a cover, agenda,\n"
            "  section dividers, KPI tiles, comparison panels, timelines, numbered rows\n"
            "  and card layouts. Write for those shapes, not for a wall of bullets.\n\n"
            "DECK STRUCTURE\n"
            "- Produce 8-12 slides with a clear narrative arc.\n"
            "- Slide 1 is the title: one # heading only. The first bullet becomes the subtitle.\n"
            "- Slide 2 should be an agenda or 'What we will cover' with 4-6 bullets.\n"
            "- Use a section-divider slide (a # heading with no bullets) before each major part.\n"
            "- Content slides need 1-3 short bullets. One idea per bullet, ideally 8-16 words.\n"
            "- Write bullets with a colon when a fact has a label, e.g. 'Revenue: $4.8M in Q3'.\n"
            "- Add a chart line when a slide has comparable numbers, e.g.\n"
            "  '[chart: bar] Quarterly revenue ($M) | Q1: 4.2 | Q2: 5.1 | Q3: 6.0'.\n"
            "  Supported chart types: bar, line, area, pie, donut.\n"
            "  The exporter turns labelled facts into KPI tiles and other grouped content into cards.\n"
            "- For a metrics slide, give every bullet the same 'Label: value unit' shape.\n"
            "- For a comparison slide, title it 'Current vs proposed' (or 'Before vs after') and\n"
            "  prefix bullets with 'Current:' / 'Proposed:' so the exporter can split the columns.\n"
            "- For a roadmap slide, prefix each bullet with a quarter, phase or date (Q4, 2027, Phase 2).\n"
            "- Use a one-bullet slide for a strong quote or headline finding.\n"
            "- Include at least one metrics or chart slide, one risks or trade-offs slide, one roadmap or\n"
            "  timeline slide, and one next-steps slide.\n"
            "- Close with a clear recommendation or ask titled 'The ask' or 'Next steps'.\n\n"
            "CONTENT QUALITY\n"
            "- Every slide title should make a claim, not just name a topic.\n"
            "- Prefer concrete numbers, names, dates and comparisons over generic statements.\n"
            "- Do not invent data. If an exact figure is unavailable, state the estimate and its basis.\n"
            "- Vary slide shapes: do not make every slide a four-card grid or a bullet list.\n"
            "- Do not use Markdown tables, code fences inside the block, emojis or raw HTML.\n"
            "- Never add product branding, watermarks, 'Prepared by PaliMind', or app names.\n"
            "- Do not add speaker notes, commentary about the deck, or a summary after the fence."
        ),
    },
    {
        "id": "commit",
        "name": "Commit changes",
        "description": "Stage and commit the current workspace changes with a clear message.",
        "category": "engineering",
        "command": "/commit",
        "tools": ["run_shell", "read_file", "list_files", "grep_files"],
        "instructions": (
            "Commit method: inspect the working tree first (git status, git diff). "
            "Group changes into one logical commit, write a concise imperative "
            "commit message describing the why, stage only the intended files and "
            "commit. Never force-push and never commit secrets."
        ),
    },

    {
        "id": "chart-builder",
        "name": "Chart builder",
        "description": "Turn numbers or a CSV/XLSX file into a clear chart and explain it.",
        "category": "data",
        "command": "/chart",
        "tools": ["chart_generate", "csv_query", "xlsx_read", "read_file"],
        "instructions": (
            "Chart method: identify the data source and the comparison the user needs. "
            "Profile the columns, choose bar/line/area/pie/donut, generate a PNG chart, "
            "and return the chart plus 3-5 short takeaways. State the unit and any rows "
            "excluded. Do not invent values; if a column is ambiguous, ask or label the assumption."
        ),
    },
    {
        "id": "dashboard-builder",
        "name": "Dashboard",
        "description": "Build a compact HTML dashboard from a spreadsheet or dataset.",
        "category": "data",
        "command": "/dashboard",
        "tools": ["chart_generate", "csv_query", "xlsx_read", "run_python"],
        "instructions": (
            "Dashboard method: inspect the dataset columns first. Choose 3-6 metrics and "
            "2-4 charts that answer the user's question. Return one self-contained fenced "
            "```html dashboard with inline CSS, real numbers and labels. No external assets, "
            "no lorem ipsum. Include the data source, date range and any assumptions."
        ),
    },
    {
        "id": "executive-brief",
        "name": "Executive brief",
        "description": "Write a cited one-page brief from workspace files or web sources.",
        "category": "writing",
        "command": "/brief",
        "tools": ["document_search", "summarize", "query_graph", "read_file"],
        "instructions": (
            "Brief method: lead with the decision or headline. Then give the three most "
            "important findings, each with evidence and a citation. Add implications, risks "
            "and a recommended next step. Keep it under 700 words. Separate verified facts "
            "from estimates and say what is missing."
        ),
    },
    {
        "id": "document-compare",
        "name": "Compare documents",
        "description": "Compare two documents, versions or contracts for changes and conflicts.",
        "category": "analysis",
        "command": "/compare-docs",
        "tools": ["document_search", "read_file", "summarize"],
        "instructions": (
            "Comparison method: identify both documents and their versions. Produce a table "
            "of material changes (added, removed, changed, unchanged), then call out conflicts, "
            "risks and ambiguous wording. Quote the exact passage for every finding. Do not "
            "treat formatting-only differences as material."
        ),
    },
    {
        "id": "diagram-builder",
        "name": "Diagram",
        "description": "Turn code or notes into an architecture, flow or sequence diagram.",
        "category": "engineering",
        "command": "/diagram",
        "tools": ["read_file", "list_files", "glob_files", "grep_files"],
        "instructions": (
            "Diagram method: read the relevant code/notes first. Choose the smallest useful "
            "diagram type (flowchart, sequence, ER, state or C4). Return one fenced ```mermaid "
            "block with short labels and no decorative nodes. Add a 2-4 line explanation of "
            "the main path and any assumption."
        ),
    },
    {
        "id": "deck-from-document",
        "name": "Deck from document",
        "description": "Turn a report, notes or chat answer into a designed slide deck.",
        "category": "writing",
        "command": "/deck-from-doc",
        "tools": ["document_search", "read_file", "summarize"],
        "instructions": (
            "Deck method: read the source and identify the narrative arc. Return exactly one "
            "fenced ```slides block with 8-12 slides, claim-style titles, 1-3 short bullets per "
            "slide, and at least one metrics or chart slide. Use [layout: ...] hints and the "
            "[chart: type] Title (unit) | Label: value format. Include an agenda, a section "
            "divider, a risks slide and a closing ask. No product branding."
        ),
    },
    {
        "id": "data-audit",
        "name": "Data audit",
        "description": "Profile a CSV/XLSX, find quality issues and produce a cleaned export.",
        "category": "data",
        "command": "/data-audit",
        "tools": ["csv_query", "xlsx_read", "xlsx_write", "run_python", "chart_generate"],
        "instructions": (
            "Data-audit method: report row/column counts, types, missing values, duplicates, "
            "outliers and suspicious categories. Show a small sample. Explain the cleaning "
            "steps you recommend, apply only safe transformations, and write a cleaned file "
            "when the user asked for one. Never silently drop rows; log every exclusion."
        ),
    },
    {
        "id": "table-extractor",
        "name": "Extract table",
        "description": "Pull tables from PDFs or images into clean CSV/XLSX.",
        "category": "data",
        "command": "/extract-table",
        "tools": ["pdf_read", "image_ocr", "xlsx_write", "run_python"],
        "instructions": (
            "Table-extraction method: identify the table boundaries, preserve header names "
            "and units, and flag merged or missing cells. Return the table as Markdown for "
            "review and, when asked, write a CSV/XLSX export. Include the source file, page "
            "and any extraction uncertainty."
        ),
    },
    {
        "id": "decision-matrix",
        "name": "Decision matrix",
        "description": "Compare options with weighted criteria and a clear recommendation.",
        "category": "analysis",
        "command": "/decision",
        "tools": [],
        "instructions": (
            "Decision method: list the options, define 4-6 criteria, assign weights that sum "
            "to 100%, and score each option 1-5 with a short rationale. Show the weighted table, "
            "run a sensitivity check on the top two, and end with a recommendation and the "
            "conditions that would change it. Label assumptions."
        ),
    },
    {
        "id": "premortem",
        "name": "Premortem",
        "description": "Find the ways a plan could fail before it does.",
        "category": "analysis",
        "command": "/premortem",
        "tools": [],
        "instructions": (
            "Premortem method: assume the plan failed. List the 6-10 most plausible failure "
            "modes, rank them by likelihood and impact, and give an early warning signal and "
            "mitigation for each. Separate internal execution risks from external/market risks. "
            "End with the three risks to watch first."
        ),
    },
    {
        "id": "study-guide",
        "name": "Study guide",
        "description": "Turn notes or PDFs into a summary, flashcards and a quiz.",
        "category": "writing",
        "command": "/study",
        "tools": ["document_search", "summarize", "read_file"],
        "instructions": (
            "Study method: produce a one-page summary, 8-12 question/answer flashcards and a "
            "5-question quiz with an answer key. Cover definitions, mechanisms, comparisons and "
            "common mistakes. Cite the source section for each card. Do not invent facts."
        ),
    },
    {
        "id": "email-draft",
        "name": "Email draft",
        "description": "Draft or rewrite an email in the requested tone and length.",
        "category": "writing",
        "command": "/email",
        "tools": [],
        "instructions": (
            "Email method: ask for the recipient, goal and tone only if missing. Write a clear "
            "subject line, a short opening, the ask, the necessary context and a close. Keep it "
            "under 180 words unless the user asks for detail. Offer one shorter variant when the "
            "stakes are high."
        ),
    },
    {
        "id": "translator",
        "name": "Translate",
        "description": "Translate text while preserving structure and terminology.",
        "category": "writing",
        "command": "/translate",
        "tools": [],
        "instructions": (
            "Translation method: identify source and target language. Preserve headings, lists, "
            "tables and code. Keep product names and technical terms consistent; give the English "
            "term in parentheses on first use when helpful. Flag idioms or ambiguous passages "
            "instead of guessing."
        ),
    },
    {
        "id": "thread-summary",
        "name": "Summarize thread",
        "description": "Summarize a long conversation into decisions, actions and open questions.",
        "category": "writing",
        "command": "/summarize-thread",
        "tools": ["summarize"],
        "instructions": (
            "Thread-summary method: produce a one-line summary, then sections for Decisions, "
            "Action items (owner/date if stated), Open questions and Key facts. Keep it under "
            "400 words. Do not add new recommendations unless asked."
        ),
    },
    {
        "id": "ocr-extract",
        "name": "OCR",
        "description": "Extract text and tables from images or scanned PDFs.",
        "category": "data",
        "command": "/ocr",
        "tools": ["image_ocr", "pdf_read"],
        "instructions": (
            "OCR method: extract the text faithfully, preserve reading order and table structure, "
            "and mark uncertain characters. Do not silently correct names, numbers or units. "
            "Return clean Markdown and list the source files."
        ),
    },
    {
        "id": "transcribe-media",
        "name": "Transcribe",
        "description": "Transcribe audio/video and extract decisions and action items.",
        "category": "writing",
        "command": "/transcribe",
        "tools": ["audio_transcribe", "video_frames"],
        "instructions": (
            "Transcription method: produce a speaker-labelled transcript when possible, then a "
            "short summary, decisions, action items and open questions. Include timestamps for "
            "important moments. Mark inaudible sections instead of guessing."
        ),
    },
    {
        "id": "pdf-tools",
        "name": "PDF tools",
        "description": "Merge, split, rotate or extract content from PDFs.",
        "category": "data",
        "command": "/pdf",
        "tools": ["pdf_merge", "pdf_split", "pdf_rotate", "pdf_read"],
        "instructions": (
            "PDF method: confirm the operation and file order before writing anything. Perform "
            "only the requested operation, report the output path and page count, and preserve "
            "the originals. For extraction, cite page numbers."
        ),
    },
    {
        "id": "image-maker",
        "name": "Image",
        "description": "Generate an illustration, diagram or cover image.",
        "category": "media",
        "command": "/image",
        "tools": ["image_generate"],
        "instructions": (
            "Image method: turn the request into a clear visual brief (subject, composition, "
            "style, aspect ratio, text to include). Generate one image, then describe what it "
            "shows and offer one concrete revision. Do not add brand marks unless asked."
        ),
    },
]

# Skills offered through the bundled marketplace. They are not installed until
# the user explicitly installs them.
MARKETPLACE_CATALOG: list[dict[str, Any]] = [
    {
        "id": "release-notes",
        "name": "Release notes",
        "description": "Turn merged changes into user-facing release notes.",
        "category": "engineering",
        "command": "/release-notes",
        "version": "1.0.0",
        "author": "PaliMind",
        "tools": ["run_shell", "read_file", "grep_files"],
        "instructions": (
            "Release-notes method: collect the commits/changes since the last tag. "
            "Group them into Added, Changed, Fixed and Removed. Write each entry in "
            "plain language for end users, not developers. Omit internal refactors "
            "unless they change behaviour."
        ),
    },
    {
        "id": "meeting-notes",
        "name": "Meeting notes",
        "description": "Summarise a transcript into decisions and action items.",
        "category": "writing",
        "command": "/meeting",
        "version": "1.0.0",
        "author": "PaliMind",
        "tools": ["document_search", "summarize"],
        "instructions": (
            "Meeting-notes method: read the transcript, then output: a one-line "
            "summary, the key decisions, and a table of action items with owner and "
            "due date when stated. Distinguish decisions from open questions."
        ),
    },
    {
        "id": "security-audit",
        "name": "Security audit",
        "description": "Audit code for common security weaknesses.",
        "category": "engineering",
        "command": "/security-audit",
        "version": "1.0.0",
        "author": "PaliMind",
        "tools": ["read_file", "list_files", "grep_files", "run_shell"],
        "instructions": (
            "Security method: look for injection, path traversal, unsafe "
            "deserialization, secrets in code, missing authorization, and SSRF. For "
            "each finding give the location, the attack scenario, severity, and a "
            "concrete remediation. Do not invent issues; mark uncertain items."
        ),
    },
]


def _normalize_skill(data: dict[str, Any], *, builtin: bool) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    sid = str(data.get("id") or "").strip()
    if not sid:
        return None
    tools = data.get("tools", [])
    if not isinstance(tools, list):
        tools = [tools]
    compose = data.get("compose", [])
    if not isinstance(compose, list):
        compose = [compose]
    return {
        "id": sid,
        "name": str(data.get("name") or sid),
        "description": str(data.get("description", "")),
        "category": str(data.get("category", "custom")),
        "command": str(data.get("command", "") or ""),
        "tools": [str(t) for t in tools if isinstance(t, str) and t],
        "compose": [str(c) for c in compose if isinstance(c, str) and c],
        "instructions": str(data.get("instructions", "")),
        "version": str(data.get("version", "") or ""),
        "author": str(data.get("author", "") or ""),
        "tags": [str(t) for t in data.get("tags", []) if isinstance(t, str)]
        if isinstance(data.get("tags", []), list)
        else [],
        "enabled": bool(data.get("enabled", True)),
        "source": str(data.get("source", "builtin" if builtin else "user")),
        "builtin": builtin,
    }


def _load_yaml(path: Path) -> Any:
    try:
        import yaml
    except ImportError:
        return None
    try:
        return yaml.safe_load(path.read_text("utf-8"))
    except Exception:  # noqa: BLE001 - invalid YAML is skipped
        return None


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse a simple YAML frontmatter block from a SKILL.md file."""
    raw = str(text or "")
    if not raw.startswith("---"):
        return {}, raw.strip()
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return {}, raw.strip()
    header = parts[1]
    body = parts[2].strip()
    metadata: dict[str, Any] = {}
    current_key = ""
    for line in header.splitlines():
        if not line.strip():
            continue
        if line.startswith((" ", "\t")) and current_key:
            metadata[current_key] = str(metadata.get(current_key) or "") + "\n" + line.strip()
            continue
        key, _, value = line.partition(":")
        if not _:
            continue
        current_key = key.strip()
        metadata[current_key] = value.strip().strip('"').strip("'")
    return metadata, body


def _load_skill_md(folder: Path) -> dict[str, Any] | None:
    path = folder / "SKILL.md"
    if not path.is_file():
        return None
    try:
        text = path.read_text("utf-8")
    except OSError:
        return None
    meta, body = _parse_frontmatter(text)
    data = dict(meta)
    data.setdefault("id", folder.name)
    data.setdefault("name", data.get("name") or folder.name)
    data.setdefault("description", data.get("description") or "")
    data.setdefault("instructions", body)
    data.setdefault("source", "folder")
    tools = data.get("tools")
    if isinstance(tools, str):
        data["tools"] = [part.strip() for part in tools.split(",") if part.strip()]
    skill = _normalize_skill(data, builtin=False)
    if skill is not None:
        skill["path"] = str(path)
        skill["source"] = "folder"
    return skill


def _load_skill_file(path: Path) -> dict[str, Any] | None:
    try:
        if path.suffix.lower() in (".yaml", ".yml"):
            data = _load_yaml(path)
        else:
            data = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    data.setdefault("id", path.stem)
    return _normalize_skill(data, builtin=False)


def _load_user_skills(directory: Path | None = None) -> list[dict[str, Any]]:
    root = directory if directory is not None else SKILLS_DIR
    if not root.is_dir():
        return []
    skills: list[dict[str, Any]] = []
    seen: set[str] = set()
    for pattern in ("*.json", "*.yaml", "*.yml"):
        for path in sorted(root.glob(pattern)):
            skill = _load_skill_file(path)
            if skill is None or skill["id"] in seen:
                continue
            seen.add(skill["id"])
            skills.append(skill)
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        skill = _load_skill_md(folder)
        if skill is None or skill["id"] in seen:
            continue
        seen.add(skill["id"])
        skills.append(skill)
    return skills


def list_skills(workspace_root: Path | str | None = None) -> list[dict[str, Any]]:
    """All skills (built-ins + user files, user overriding by id).

    ``workspace_root`` adds per-workspace skills from
    ``<workspace_root>/.palimind/skills`` which take precedence over global
    user skills.
    """
    merged: dict[str, dict[str, Any]] = {}
    for builtin in BUILTIN_SKILLS:
        normalized = _normalize_skill(builtin, builtin=True)
        if normalized is not None:
            merged[normalized["id"]] = normalized
    for skill in _load_user_skills():
        merged[skill["id"]] = skill
    for skill in _PLUGIN_SKILLS.values():
        merged[skill["id"]] = skill
    if workspace_root:
        ws_dir = Path(workspace_root) / WORKSPACE_SKILLS_SUBDIR
        for skill in _load_user_skills(ws_dir):
            skill["source"] = "workspace"
            merged[skill["id"]] = skill
    return sorted(merged.values(), key=lambda s: s["id"])


def get_skill(skill_id: str, workspace_root: Path | str | None = None) -> dict[str, Any] | None:
    for skill in list_skills(workspace_root):
        if skill["id"] == skill_id:
            return skill
    return None


def expand_skill(
    skill_id: str,
    _seen: set[str] | None = None,
    workspace_root: Path | str | None = None,
) -> dict[str, Any] | None:
    """Resolve a skill including everything it composes (cycle-safe)."""
    seen = _seen if _seen is not None else set()
    if skill_id in seen:
        return None
    seen.add(skill_id)
    skill = get_skill(skill_id, workspace_root)
    if skill is None or not skill.get("enabled", True):
        return None
    tools = list(skill.get("tools", []))
    instructions = [skill.get("instructions", "").strip()]
    for composed_id in skill.get("compose", []):
        composed = expand_skill(composed_id, seen, workspace_root)
        if composed is None:
            continue
        for t in composed.get("tools", []):
            if t not in tools:
                tools.append(t)
        if composed.get("instructions"):
            instructions.append(composed["instructions"].strip())
    return {
        **skill,
        "tools": tools,
        "instructions": "\n\n".join(i for i in instructions if i),
    }


def skill_index(
    skill_ids: list[str] | None, workspace_root: Path | str | None = None
) -> str:
    """A compact skill catalogue for the prompt.

    Only the id and description are sent.  The body is read with
    :func:`read_skill` when the task actually matches, so fifty skills cost
    fifty lines instead of fifty pages.
    """
    entries: list[str] = []
    for sid in skill_ids or []:
        skill = expand_skill(str(sid), workspace_root=workspace_root)
        if not skill or not skill.get("enabled", True):
            continue
        description = str(skill.get("description") or "").strip()
        line = f"- {skill['id']}: {skill.get('name') or skill['id']}"
        if description:
            line += f" — {description}"
        entries.append(line)
    if not entries:
        return ""
    return (
        "[SKILLS]\n"
        "Read a skill before using its procedure. Call read_skill with its id.\n"
        + "\n".join(entries)
        + "\n"
    )


def read_skill(
    skill_id: str,
    workspace_root: Path | str | None = None,
    *,
    max_chars: int = 12_000,
) -> str:
    """Return the full instructions for one skill, bounded for the prompt."""
    skill = expand_skill(str(skill_id or "").strip(), workspace_root=workspace_root)
    if not skill:
        return f"Error: unknown or disabled skill '{skill_id}'."
    body = str(skill.get("instructions") or "").strip()
    if not body:
        return f"Skill '{skill['id']}' has no instructions."
    if len(body) > max_chars:
        body = body[:max_chars] + "\n… (skill truncated)"
    return f"## Skill: {skill.get('name') or skill['id']}\n{body}"


def skill_tools(skill_ids: list[str] | None, workspace_root: Path | str | None = None) -> list[str]:
    """Union of the tools declared by the given skills (unknown ids ignored)."""
    tools: list[str] = []
    for sid in skill_ids or []:
        skill = expand_skill(str(sid), workspace_root=workspace_root)
        if skill:
            for t in skill.get("tools", []):
                if t not in tools:
                    tools.append(t)
    return tools


def skill_instructions(
    skill_ids: list[str] | None, workspace_root: Path | str | None = None
) -> str:
    """Concatenated instructions block for the given skills, or ''."""
    blocks: list[str] = []
    for sid in skill_ids or []:
        skill = expand_skill(str(sid), workspace_root=workspace_root)
        if skill and skill.get("instructions", "").strip():
            blocks.append(f"## Skill: {skill['name']}\n{skill['instructions'].strip()}")
    if not blocks:
        return ""
    return "[SKILLS]\n" + "\n\n".join(blocks) + "\n"


# ── slash commands ────────────────────────────────────────────────────────


def skill_commands(workspace_root: Path | str | None = None) -> list[dict[str, Any]]:
    """All installed skills that expose a slash command."""
    commands: list[dict[str, Any]] = []
    for skill in list_skills(workspace_root):
        command = str(skill.get("command", "") or "")
        if command and skill.get("enabled", True):
            commands.append(
                {
                    "command": command,
                    "skill_id": skill["id"],
                    "name": skill["name"],
                    "description": skill["description"],
                    "category": skill["category"],
                }
            )
    return sorted(commands, key=lambda c: c["command"])


def resolve_command(text: str, workspace_root: Path | str | None = None) -> dict[str, Any] | None:
    """Resolve ``/command rest of input`` to its skill and remaining input."""
    raw = str(text or "").strip()
    if not raw.startswith("/"):
        return None
    head, _, rest = raw.partition(" ")
    command = head.strip()
    for entry in skill_commands(workspace_root):
        if entry["command"].lower() == command.lower():
            skill = get_skill(entry["skill_id"], workspace_root)
            return {
                "command": command,
                "skill": skill,
                "input": rest.strip(),
            }
    return None


# ── validation, install, marketplace ──────────────────────────────────────


def validate_skill(data: dict[str, Any]) -> str | None:
    """Return an error string for an invalid skill, else None."""
    if not isinstance(data, dict):
        return "skill must be an object"
    sid = str(data.get("id", "")).strip()
    if not _ID_RE.match(sid):
        return "id must be 1-64 chars of letters, digits, underscore or dash"
    name = str(data.get("name", "")).strip()
    if not name:
        return "name is required"
    if len(name) > 120:
        return "name must be at most 120 characters"
    instructions = str(data.get("instructions", ""))
    if len(instructions) > SKILL_MAX_INSTRUCTIONS:
        return f"instructions exceed {SKILL_MAX_INSTRUCTIONS} characters"
    command = str(data.get("command", "") or "").strip()
    if command and not _COMMAND_RE.match(command):
        return "command must look like /name (letters, digits, dash)"
    tools = data.get("tools", [])
    if not isinstance(tools, list):
        return "tools must be a list"
    if tools:
        from palimind.llm.mixture_of_expert.tools import get_tool_names

        known = set(get_tool_names())
        unknown = [str(t) for t in tools if str(t) not in known]
        if unknown:
            return f"unknown tools: {', '.join(unknown)}"
    compose = data.get("compose", [])
    if not isinstance(compose, list):
        return "compose must be a list"
    for composed in compose:
        if not _ID_RE.match(str(composed)):
            return f"invalid composed skill id: {composed}"
    return None


def _skill_write_path(skill_id: str, workspace_root: Path | str | None = None) -> Path:
    safe = "".join(c for c in str(skill_id) if c.isalnum() or c in "-_")
    if workspace_root:
        return Path(workspace_root) / WORKSPACE_SKILLS_SUBDIR / f"{safe}.json"
    return SKILLS_DIR / f"{safe}.json"


def install_skill_folder(data: dict[str, Any], *, overwrite: bool = False) -> dict[str, Any]:
    """Write a skill in the Agent Skills folder layout (``<id>/SKILL.md``)."""
    error = validate_skill(data)
    if error:
        raise ValueError(error)
    sid = str(data["id"])
    folder = SKILLS_DIR / "".join(c for c in sid if c.isalnum() or c in "-_")
    path = folder / "SKILL.md"
    if path.exists() and not overwrite:
        raise ValueError(f"skill folder '{sid}' already exists")
    folder.mkdir(parents=True, exist_ok=True)
    frontmatter = [
        "---",
        f"name: {sid}",
        f"description: {str(data.get('description') or '')[:1024]}",
    ]
    if data.get("tools"):
        frontmatter.append("tools: " + ", ".join(str(t) for t in data["tools"]))
    if data.get("command"):
        frontmatter.append(f"command: {data['command']}")
    frontmatter.append("---")
    path.write_text("\n".join(frontmatter) + "\n\n" + str(data.get("instructions") or ""), "utf-8")
    return _load_skill_md(folder) or {}


def install_skill(
    data: dict[str, Any],
    *,
    source: str = "user",
    overwrite: bool = False,
    workspace_root: Path | str | None = None,
) -> dict[str, Any]:
    """Validate and persist a skill to the global skills directory.

    Raises ``ValueError`` on validation failure or when the skill is built-in
    and *overwrite* is False.
    """
    error = validate_skill(data)
    if error:
        raise ValueError(error)
    sid = str(data["id"])
    existing = get_skill(sid, workspace_root)
    if existing and existing.get("builtin") and not overwrite:
        raise ValueError(f"'{sid}' is a built-in skill; pass overwrite to replace it")
    target = _skill_write_path(sid, workspace_root)
    if target.exists() and not overwrite:
        raise ValueError(f"skill '{sid}' already exists")
    normalized = _normalize_skill(data, builtin=False)
    if normalized is None:
        raise ValueError("invalid skill")
    payload = {
        **normalized,
        "source": "workspace" if workspace_root else source,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2), "utf-8")
    return payload


def uninstall_skill(skill_id: str, workspace_root: Path | str | None = None) -> bool:
    """Remove a user or workspace skill. Built-ins cannot be removed."""
    skill = get_skill(skill_id, workspace_root)
    if skill is None or skill.get("builtin"):
        return False
    path = _skill_write_path(skill_id, workspace_root)
    if path.exists():
        try:
            path.unlink()
            return True
        except OSError:
            return False
    return False


def recommend_skills(
    query: str,
    *,
    workspace_root: Path | str | None = None,
    context: str = "",
    limit: int = 6,
) -> list[dict[str, Any]]:
    """Rank installed skills by keyword overlap with the prompt and context."""
    words = {
        word
        for word in re.findall(r"[a-z0-9]{3,}", f"{query} {context}".lower())
        if word not in {"the", "and", "for", "with", "this", "that", "from", "into", "your"}
    }
    ranked: list[tuple[int, dict[str, Any]]] = []
    for skill in list_skills(workspace_root):
        if not skill.get("enabled", True):
            continue
        haystack = " ".join(
            [
                str(skill.get("name") or ""),
                str(skill.get("description") or ""),
                str(skill.get("category") or ""),
                " ".join(skill.get("tags") or []),
                str(skill.get("command") or ""),
            ]
        ).lower()
        score = sum(2 if word in haystack else 0 for word in words)
        if score > 0:
            ranked.append((score, skill))
    ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
    return [skill for _score, skill in ranked[: max(1, min(int(limit or 6), 20))]]


def export_skill(skill_id: str) -> dict[str, Any] | None:
    """Serialize a skill (expanded) for sharing."""
    skill = expand_skill(skill_id)
    if skill is None:
        return None
    return {
        "id": skill["id"],
        "name": skill["name"],
        "description": skill["description"],
        "category": skill["category"],
        "command": skill.get("command", ""),
        "version": skill.get("version", ""),
        "author": skill.get("author", ""),
        "tools": skill.get("tools", []),
        "instructions": skill.get("instructions", ""),
    }


def list_marketplace() -> list[dict[str, Any]]:
    """Bundled marketplace entries, annotated with installed state."""
    if not SKILLS_ENABLE_MARKETPLACE:
        return []
    installed = {s["id"] for s in list_skills()}
    return [{**entry, "installed": entry["id"] in installed} for entry in MARKETPLACE_CATALOG]


def install_from_marketplace(skill_id: str, *, overwrite: bool = False) -> dict[str, Any]:
    """Install a skill from the bundled marketplace catalog."""
    if not SKILLS_ENABLE_MARKETPLACE:
        raise ValueError("the skill marketplace is disabled")
    entry = next((e for e in MARKETPLACE_CATALOG if e["id"] == skill_id), None)
    if entry is None:
        raise ValueError(f"unknown marketplace skill: {skill_id}")
    return install_skill(entry, source="marketplace", overwrite=overwrite)


def register_plugin_skill(data: dict[str, Any]) -> dict[str, Any]:
    """Register an in-memory skill supplied by a plugin (not persisted)."""
    error = validate_skill(data)
    if error:
        raise ValueError(error)
    skill = _normalize_skill(data, builtin=False)
    if skill is None:
        raise ValueError("invalid skill")
    skill = {**skill, "source": "plugin"}
    _PLUGIN_SKILLS[skill["id"]] = skill
    return skill


_PLUGIN_SKILLS: dict[str, dict[str, Any]] = {}


__all__ = [
    "BUILTIN_SKILLS",
    "MARKETPLACE_CATALOG",
    "SKILLS_DIR",
    "WORKSPACE_SKILLS_SUBDIR",
    "expand_skill",
    "export_skill",
    "get_skill",
    "install_from_marketplace",
    "install_skill",
    "install_skill_folder",
    "list_marketplace",
    "list_skills",
    "register_plugin_skill",
    "recommend_skills",
    "resolve_command",
    "skill_commands",
    "skill_instructions",
    "skill_tools",
    "uninstall_skill",
    "validate_skill",
]
