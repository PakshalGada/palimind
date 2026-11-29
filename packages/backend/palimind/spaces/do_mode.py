"""Do mode: turn a knowledge space into a finished deliverable.

Ask answers a question; Do builds an artifact (notes, brief, document, deck)
from the space's evidence and writes it back as a source, so the result is
searchable next time and the space keeps the work.

Everything here is space-scoped and stateless: no agents, no queues.  The
gathering step is deliberately cheap — per-file summaries for breadth plus
hybrid-search passages for depth — so a corpus-wide task stays inside one
model context.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any

from fastapi.responses import StreamingResponse

from palimind.config import load_config
from palimind.memory.session_store import (
    append_message_to_session,
    background_update_memory,
)

logger = logging.getLogger(__name__)

_SLASH_RE = re.compile(r"^\s*/([a-z][a-z0-9_-]*)\s*", re.IGNORECASE)
_BROAD_RE = re.compile(
    r"\b(all|every|each|entire|whole|across|everything|full|complete)\b", re.IGNORECASE
)
_LEAD_RE = re.compile(
    r"^(?:please\s+)?(?:make|create|write|build|generate|produce|turn|draft|prepare|give)"
    r"\s+(?:me\s+)?(?:a|an|the|some)?\s*",
    re.IGNORECASE,
)
_KIND_RE = re.compile(
    r"^(?:(?:short|quick|detailed|one[- ]page|full)\s+)?"
    r"(?:notes?|brief(?:ing)?|summar(?:y|ies)|summari[sz]e|deck|presentation|slides?|"
    r"docx|word(?:\s+(?:document|file))?|document|report|pdf|timeline|comparison|compare)"
    r"\s*(?:about|on|of|for|from)?\s*",
    re.IGNORECASE,
)

# Canonical deliverable -> label, message format, and the writing brief.
DELIVERABLES: dict[str, dict[str, str]] = {
    "notes": {
        "label": "notes",
        "format": "md",
        "brief": (
            "Write concise, well-structured Markdown notes. Use short sections and "
            "bullets. Include a 'Key quotes' section with verbatim quotes and [n] markers."
        ),
    },
    "brief": {
        "label": "brief",
        "format": "md",
        "brief": (
            "Write a one-page briefing: '## Bottom line' (2-3 sentences), "
            "'## Key points', '## Evidence', and '## Open questions'. Keep it tight."
        ),
    },
    "summary": {
        "label": "summary",
        "format": "md",
        "brief": (
            "Write a tight summary: a three-sentence overview, then bullet coverage of "
            "the themes, then a '## Gaps' section for anything the sources do not answer."
        ),
    },
    "timeline": {
        "label": "timeline",
        "format": "md",
        "brief": (
            "Write a chronology as a Markdown table with columns "
            "Date | What happened | Source. Order oldest to newest."
        ),
    },
    "compare": {
        "label": "comparison",
        "format": "md",
        "brief": (
            "Write a comparison: a Markdown matrix (Aspect | Option A | Option B | Notes) "
            "followed by '## Where they disagree' and '## Bottom line'."
        ),
    },
    "deck": {
        "label": "slide deck",
        "format": "pptx",
        "brief": (
            "Write a slide outline only. Each slide starts with '## Slide title' on its own "
            "line, followed by 3-6 short '- ' bullets. Produce 8-12 slides. Slide 1 is the "
            "title slide. No prose outside the outline."
        ),
    },
    "document": {
        "label": "document",
        "format": "md",
        "brief": (
            "Write a complete, structured Markdown document with a title, numbered "
            "sections, short paragraphs, and bullets where useful."
        ),
    },
    "docx": {
        "label": "Word document",
        "format": "docx",
        "brief": (
            "Write a complete, structured Markdown document with a title, numbered "
            "sections, short paragraphs, and bullets where useful."
        ),
    },
    "pdf": {
        "label": "PDF report",
        "format": "pdf",
        "brief": (
            "Write a complete, structured Markdown report with a title, numbered "
            "sections, short paragraphs, and bullets where useful."
        ),
    },
}

_ALIASES = {
    "note": "notes",
    "notes": "notes",
    "summary": "summary",
    "summarise": "summary",
    "summarize": "summary",
    "brief": "brief",
    "briefing": "brief",
    "docx": "docx",
    "word": "docx",
    "doc": "document",
    "document": "document",
    "pdf": "pdf",
    "report": "pdf",
    "pptx": "deck",
    "ppt": "deck",
    "deck": "deck",
    "slides": "deck",
    "slide": "deck",
    "presentation": "deck",
    "timeline": "timeline",
    "chronology": "timeline",
    "compare": "compare",
    "comparison": "compare",
}

_NATURAL = (
    (r"\b(pptx|powerpoint|deck|slide deck|slides|presentation)\b", "deck"),
    (r"\b(docx|word document|word file)\b", "docx"),
    (r"\b(pdf|report)\b", "pdf"),
    (r"\b(document)\b", "document"),
    (r"\b(timeline|chronology|chronological)\b", "timeline"),
    (r"\b(compare|comparison|contrast)\b", "compare"),
    (r"\b(one[- ]pager|briefing|brief)\b", "brief"),
    (r"\b(summary|summarise|summarize)\b", "summary"),
    (r"\b(notes?|note[- ]taking)\b", "notes"),
)

# Keep the evidence well inside a local model's context window.
_EVIDENCE_BUDGET = 26_000
_SUMMARY_BUDGET = 11_000
_ENTRY_MAX = 2_600
_OVERVIEW_MAX = 60
_PASSAGES_MAX = 14


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def _reasoning(text: str) -> str:
    return _sse({"type": "reasoning", "text": text})


def parse_do_request(text: str) -> dict[str, Any]:
    """Extract the deliverable, title and instruction from a Do message."""
    raw = (text or "").strip()
    deliverable = ""
    command = ""

    match = _SLASH_RE.match(raw)
    if match and match.group(1).lower() in _ALIASES:
        command = match.group(1).lower()
        deliverable = _ALIASES[command]
        raw = raw[match.end() :].strip()

    if not deliverable:
        lowered = raw.lower()
        for pattern, kind in _NATURAL:
            if re.search(pattern, lowered):
                deliverable = kind
                break
    if not deliverable:
        deliverable = "notes"

    instruction = raw or "Summarise this knowledge space."
    title = _title_for(instruction, deliverable)
    spec = DELIVERABLES[deliverable]
    return {
        "deliverable": deliverable,
        "label": spec["label"],
        "format": spec["format"],
        "command": command,
        "title": title,
        "instruction": instruction,
        "broad": bool(_BROAD_RE.search(instruction)) or deliverable in {
            "deck",
            "brief",
            "timeline",
            "compare",
            "summary",
        },
    }


def _title_for(instruction: str, deliverable: str) -> str:
    text = _LEAD_RE.sub("", instruction.strip()).strip()
    text = _KIND_RE.sub("", text).strip(" .:-")
    text = re.sub(r"\s+", " ", text)
    if not text:
        text = DELIVERABLES.get(deliverable, {}).get("label", "Notes").title()
    text = text[:80]
    return text[:1].upper() + text[1:]


def _generated_paths(root: Path) -> set[str]:
    """Paths already produced by Do, so a task does not read its own output."""
    from palimind.storage.db import get_connection

    paths: set[str] = set()
    try:
        conn = get_connection(root)
    except Exception:  # noqa: BLE001 - a missing index just means no exclusions
        return paths
    try:
        rows = conn.execute(
            "SELECT file_path, tags FROM sources WHERE COALESCE(file_path, '') <> ''"
        ).fetchall()
    except Exception:  # noqa: BLE001
        rows = []
    finally:
        conn.close()
    for file_path, tags in rows:
        try:
            parsed = json.loads(tags or "[]")
        except (TypeError, json.JSONDecodeError):
            parsed = []
        if "generated" in parsed:
            paths.add(str(file_path))
    return paths


def gather_evidence(
    root: Path,
    query: str,
    *,
    broad: bool = False,
    ollama_url: str = "",
    chat_model: str = "",
    history: list[dict] | None = None,
    rerank: bool = False,
) -> dict[str, Any]:
    """Collect numbered, citation-ready evidence from the space.

    Retrieval goes through the same ``DocumentEngine.retrieve_context`` path Ask
    uses, so Do receives the real passages — parent sections, provenance and
    section headers included — not just file summaries. Summaries are added as
    breadth evidence for whole-space requests.
    """
    from palimind import knowledge

    root = Path(root)
    listing = knowledge.list_files(root, limit=200)
    files = listing.get("files") or []
    total = int(listing.get("total") or len(files))
    skip = _generated_paths(root)
    files = [item for item in files if str(item.get("path") or "") not in skip]
    summaries = [item for item in files if item.get("has_summary")]

    results: list[dict[str, Any]] = []
    if query:
        try:
            from palimind.document.engine import DocumentEngine

            engine = DocumentEngine(root, ollama_url, chat_model, rerank=rerank)
            context = engine.retrieve_context(query, limit=max(10, _PASSAGES_MAX), history=history)
            results = list(context.get("results") or [])
        except Exception as exc:  # noqa: BLE001 - retrieval failure must not hide summaries
            logger.debug("Do retrieval failed: %s", exc)
        if not results:
            try:
                search = knowledge.search(root, query, limit=_PASSAGES_MAX)
                for hit in search.get("results") or []:
                    results.append(
                        {
                            "file_path": hit.get("file_path") or "",
                            "section_title": hit.get("section") or "",
                            "page_number": hit.get("page"),
                            "content": hit.get("content") or "",
                            "source_id": hit.get("source_id") or "",
                            "source_url": hit.get("url") or "",
                            "source_title": hit.get("title") or "",
                            "source_site": hit.get("site") or "",
                            "source_fetched_at": hit.get("fetched_at"),
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                logger.debug("Do fallback search failed: %s", exc)

    entries: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    used_chars = 0
    seen: set[tuple[str, str, Any]] = set()

    def add(
        *,
        file_path: str,
        title: str,
        text: str,
        section: str = "",
        page: Any = None,
        url: str = "",
        site: str = "",
        snippet: str = "",
        budget: int = _EVIDENCE_BUDGET,
    ) -> bool:
        nonlocal used_chars
        if used_chars + len(text) > budget:
            return False
        number = len(entries) + 1
        entries.append(
            {
                "n": number,
                "file": file_path,
                "label": title or Path(file_path).name,
                "text": f"[{number}] {text}",
            }
        )
        citations.append(
            {
                "file": file_path,
                "section": section,
                "page": page,
                "snippet": (snippet or text)[:160],
                "chunk_id": None,
                "source_id": "",
                "url": url,
                "title": title or Path(file_path).name,
                "site": site,
                "fetched_at": None,
            }
        )
        used_chars += len(text)
        return True

    # Whole-space requests lead with one summary per file: that is the only
    # affordable way to cover hundreds of sources in one context window.
    if broad:
        for item in summaries[:_OVERVIEW_MAX]:
            path = str(item.get("path") or "")
            year = item.get("doc_year")
            kind = str(item.get("doc_type") or "document")
            meta = f"{kind}{f', {year}' if year else ''}"
            if not add(
                file_path=path,
                title=str(item.get("name") or Path(path).name),
                text=f"{item.get('name') or path} ({meta}) — {str(item.get('summary') or '')[:700]}",
                snippet=str(item.get("summary") or "")[:160],
                budget=_SUMMARY_BUDGET,
            ):
                break

    for hit in results:
        path = str(hit.get("file_path") or "")
        section = str(hit.get("section_title") or hit.get("main_section") or "")
        page = hit.get("page_number")
        content = str(hit.get("content") or "").strip()
        if not path or not content:
            continue
        key = (path, section, page)
        if key in seen:
            continue
        seen.add(key)
        where = f" — {section}" if section else ""
        where += f" (p.{page})" if page else ""
        if not add(
            file_path=path,
            title=str(hit.get("source_title") or Path(path).name),
            text=f"{Path(path).name}{where}: {content[:_ENTRY_MAX]}",
            section=section,
            page=page,
            url=str(hit.get("source_url") or ""),
            site=str(hit.get("source_site") or ""),
            snippet=content[:160],
        ):
            break

    if not entries:
        # Unindexed vector store: keep whatever summaries the space has.
        for item in summaries[:12]:
            path = str(item.get("path") or "")
            add(
                file_path=path,
                title=str(item.get("name") or Path(path).name),
                text=f"{item.get('name') or path} — {str(item.get('summary') or '')[:600]}",
                snippet=str(item.get("summary") or "")[:160],
            )

    used_sources = {entry["file"] for entry in entries if entry["file"]}
    return {
        "entries": entries,
        "citations": citations,
        "total": total,
        "used": len(used_sources),
        "with_summary": len(summaries),
        "passages": len(results),
        "query": query,
    }


def _system_prompt(parsed: dict[str, Any]) -> str:
    spec = DELIVERABLES.get(parsed["deliverable"], DELIVERABLES["notes"])
    return (
        "You are PaliMind Do, a deliverable writer working inside one knowledge space.\n"
        f"Produce: {spec['label']}.\n\n"
        f"{spec['brief']}\n\n"
        "Rules:\n"
        "- The only source of truth is the <documents> block in the user message.\n"
        "- Never invent names, numbers, dates or quotes.\n"
        "- Cite every factual claim with its document number in square brackets, e.g. [3].\n"
        "- If the documents do not answer something, say so in a short 'Gaps' note.\n"
        "- Write the deliverable itself. No preamble, no meta-commentary, no restating these rules.\n"
    )


def _user_prompt(parsed: dict[str, Any], evidence: dict[str, Any]) -> str:
    body = "\n\n".join(entry["text"] for entry in evidence["entries"])
    return (
        f"<documents consulted=\"{evidence['used']}/{evidence['total']}\">\n"
        f"{body}\n"
        "</documents>\n\n"
        f"Request: {parsed['instruction']}\n\n"
        "Write the deliverable from the documents above. Ground every factual "
        "statement in a document and cite its [n] number. Do not use outside knowledge."
    )


def _footer(evidence: dict[str, Any]) -> str:
    lines = ["", "---", "", "### Sources", ""]
    for entry in evidence["entries"]:
        label = entry.get("label") or Path(entry.get("file") or "").name
        url = ""
        for citation in evidence["citations"]:
            if citation.get("file") == entry.get("file") and citation.get("url"):
                url = citation["url"]
                break
        ref = f"[{entry['n']}] {label}"
        if url:
            ref += f" — {url}"
        lines.append(f"- {ref}")
    lines.extend(
        [
            "",
            f"_Consulted {evidence['used']} of {evidence['total']} indexed sources "
            f"({evidence['with_summary']} with summaries)._",
        ]
    )
    return "\n".join(lines)


def _save_text(
    root: Path,
    *,
    title: str,
    body: str,
    tags: list[str],
    note: str,
) -> dict[str, Any]:
    from palimind.spaces import sources as sources_mod

    saved = sources_mod.create_text_source(root, body, title=title, tags=tags, note=note)
    if saved.get("id") and not saved.get("error"):
        try:
            indexed = sources_mod.index_source(root, str(saved["id"]))
            saved = indexed if indexed.get("id") else {**saved, "index_result": indexed}
        except Exception as exc:  # noqa: BLE001 - the note is saved even if indexing fails
            saved = {**saved, "index_error": str(exc)}
    return saved


def save_deliverable(
    root: Path,
    *,
    parsed: dict[str, Any],
    body: str,
    evidence: dict[str, Any],
) -> dict[str, Any]:
    """Write the deliverable (and a searchable companion note) into the space."""
    from palimind.artifacts.export import export_bytes
    from palimind.spaces import sources as sources_mod

    root = Path(root)
    title = parsed["title"]
    fmt = parsed["format"]
    tags = ["generated", "do", parsed["deliverable"]]
    note = (
        f"Generated by Do from {evidence['used']} of {evidence['total']} sources: "
        f"{parsed['instruction'][:200]}"
    )
    text_body = f"{body.rstrip()}\n{_footer(evidence)}"

    if fmt == "md":
        return _save_text(root, title=title, body=text_body, tags=tags, note=note)

    artifact_type = "slide-outline" if fmt == "pptx" else "document"
    data, extension, _media = export_bytes(
        {"type": artifact_type, "title": title, "content": body},
        fmt,
    )
    saved = sources_mod.create_output_source(
        root,
        data,
        title=title,
        suffix=extension,
        tags=tags,
        note=note,
    )
    if saved.get("id") and not saved.get("error"):
        try:
            indexed = sources_mod.index_source(root, str(saved["id"]))
            saved = indexed if indexed.get("id") else {**saved, "index_result": indexed}
        except Exception as exc:  # noqa: BLE001 - the file is saved even if indexing fails
            saved = {**saved, "index_error": str(exc)}

    # A deck's text is mostly invisible to search after parsing, so keep the
    # outline as a companion note that retrieval can actually cite.
    if fmt == "pptx" and not saved.get("error"):
        companion = _save_text(
            root,
            title=f"{title} — outline",
            body=text_body,
            tags=[*tags, "outline"],
            note=note,
        )
        if companion.get("id"):
            saved["outline_source_id"] = companion["id"]
    return saved


async def do_mode_stream(
    q: str,
    active_sess_id: str | None,
    history_to_send: list[dict] | None,
    mid_term_summary: str | None,
    ollama_url: str,
    chat_model: str,
    active_field: Path,
    display_text: str | None = None,
    scope: str = "field",
) -> StreamingResponse:
    """SSE stream that builds a deliverable and stores it in the space."""
    visible = (display_text or q or "").strip()
    parsed = parse_do_request(visible)
    config = load_config(active_field)

    async def gen():
        if active_sess_id:
            await asyncio.to_thread(
                append_message_to_session,
                active_field,
                active_sess_id,
                "user",
                visible,
            )

        yield _reasoning(f"Do · {parsed['label']}")
        scope_note = "whole space" if parsed["broad"] else "focused search"
        yield _reasoning(f"Scope: {scope_note}. Collecting evidence…")

        try:
            evidence = await asyncio.to_thread(
                gather_evidence,
                active_field,
                parsed["title"] or parsed["instruction"],
                broad=parsed["broad"],
                ollama_url=ollama_url,
                chat_model=chat_model,
                history=history_to_send,
                rerank=bool(config.get("rerank", False)),
            )
        except Exception as exc:  # noqa: BLE001
            message = f"**Do failed:** could not read this space ({exc})."
            yield _sse({"type": "token", "text": message})
            yield _sse({"type": "done"})
            return

        if not evidence["entries"]:
            message = (
                "**Nothing to work with yet.** This space has no indexed sources, or the "
                "index is still empty. Add sources and run Sync, then try again."
            )
            yield _sse({"type": "token", "text": message})
            yield _sse({"type": "done"})
            return

        yield _reasoning(
            f"Evidence ready: {evidence.get('passages', 0)} passages from "
            f"{evidence['used']} of {evidence['total']} sources "
            f"({evidence['with_summary']} with summaries)."
        )
        yield _sse({"type": "citations", "citations": evidence["citations"]})
        yield _reasoning(f"Drafting {parsed['label']}…")

        full_text = ""
        completed = False
        persisted = False
        try:
            try:
                from palimind.generative.responder import (
                    aiter_stream,
                    generate_response_stream,
                )

                system_prompt = _system_prompt(parsed)
                stream = generate_response_stream(
                    _user_prompt(parsed, evidence),
                    "",
                    [],
                    ollama_url,
                    chat_model,
                    system_prompt,
                    history=history_to_send,
                    is_chat_only=True,
                    num_ctx=int(config.get("num_ctx") or 0) or None,
                )
                async for token in aiter_stream(stream):
                    full_text += token
                    yield _sse({"type": "token", "text": token})
                completed = True
            except Exception as exc:  # noqa: BLE001
                if not full_text:
                    full_text = f"**Do failed:** {exc}"
                    yield _sse({"type": "token", "text": full_text})
                yield _sse({"type": "error", "text": str(exc)})

            if completed and full_text.strip():
                yield _reasoning(f"Saving {parsed['label']} to this space…")
                try:
                    saved = await asyncio.to_thread(
                        save_deliverable,
                        active_field,
                        parsed=parsed,
                        body=full_text,
                        evidence=evidence,
                    )
                except Exception as exc:  # noqa: BLE001 - the answer still reaches chat
                    saved = {"error": str(exc)}
                footer = _footer(evidence)
                if saved.get("error"):
                    saved_line = f"\n_Not saved: {saved['error']}_"
                else:
                    from urllib.parse import quote

                    rel = str(saved.get("file_path") or "")
                    open_link = (
                        f" — [open](/api/files/open?path={quote(rel)}&scope={quote(scope)})"
                        if rel
                        else ""
                    )
                    saved_line = (
                        f"\n\nSaved to this space as **{parsed['title']}** "
                        f"({parsed['label']}){open_link}."
                    )
                tail = f"{footer}{saved_line}"
                full_text += tail
                yield _sse({"type": "token", "text": tail})

            if active_sess_id and full_text:
                await asyncio.to_thread(
                    append_message_to_session,
                    active_field,
                    active_sess_id,
                    "system",
                    full_text,
                    sources=[entry["file"] for entry in evidence["entries"]],
                )
                persisted = True
                asyncio.create_task(
                    background_update_memory(
                        active_field, active_sess_id, visible, full_text
                    )
                )
            yield _sse({"type": "done"})
        finally:
            # A cancelled turn never reaches the normal persist above; keep the
            # partial answer in the transcript without yielding during aclose.
            if not persisted and active_sess_id and full_text:
                try:
                    await asyncio.to_thread(
                        append_message_to_session,
                        active_field,
                        active_sess_id,
                        "system",
                        full_text,
                        sources=[entry["file"] for entry in evidence["entries"]],
                    )
                except Exception:  # noqa: BLE001 - best effort on cancel
                    pass

    return StreamingResponse(gen(), media_type="text/event-stream")
