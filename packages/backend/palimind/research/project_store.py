"""File-backed research project store (Phase 3.5).

Each project is a small JSON document under ``~/.palimind/research`` holding
notes, findings, a deduplicated source library, a timeline and saved reports.
Independent of any active knowledge base so research persists globally.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

from palimind.generative.citation import Source
from palimind.research.sources import dedupe_sources

_ID_RE = re.compile(r"^[\w-]{1,64}$")


def projects_dir() -> Path:
    return Path.home() / ".palimind" / "research"


def _project_file(project_id: str) -> Path:
    if not _ID_RE.match(project_id):
        raise ValueError(f"Invalid project_id: {project_id!r}")
    return projects_dir() / f"{project_id}.json"


def _now() -> float:
    return time.time()


def _empty_project(title: str, query: str = "") -> dict:
    now = _now()
    return {
        "id": uuid.uuid4().hex,
        "title": title or "Untitled Research",
        "query": query,
        "created_at": now,
        "updated_at": now,
        "notes": "",
        "findings": [],
        "sources": [],
        "timeline": [],
        "reports": [],
    }


def list_projects() -> list[dict]:
    directory = projects_dir()
    if not directory.exists():
        return []
    out: list[dict] = []
    for path in directory.glob("*.json"):
        try:
            data = json.loads(path.read_text("utf-8"))
        except Exception:
            continue
        out.append(
            {
                "id": data.get("id", path.stem),
                "title": data.get("title", "Untitled"),
                "query": data.get("query", ""),
                "created_at": data.get("created_at", 0),
                "updated_at": data.get("updated_at", 0),
                "source_count": len(data.get("sources", [])),
                "finding_count": len(data.get("findings", [])),
                "report_count": len(data.get("reports", [])),
            }
        )
    out.sort(key=lambda p: p.get("updated_at", 0), reverse=True)
    return out


def load_project(project_id: str) -> dict | None:
    path = _project_file(project_id)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text("utf-8"))
    except Exception:
        return None


def save_project(project: dict) -> dict:
    path = _project_file(project["id"])
    path.parent.mkdir(parents=True, exist_ok=True)
    project["updated_at"] = _now()
    path.write_text(json.dumps(project, indent=2), "utf-8")
    return project


def create_project(title: str, query: str = "") -> dict:
    project = _empty_project(title, query)
    project["timeline"].append(
        {"at": _now(), "type": "created", "text": f"Project “{project['title']}” created"}
    )
    return save_project(project)


def delete_project(project_id: str) -> bool:
    path = _project_file(project_id)
    if path.exists():
        path.unlink()
        return True
    return False


def update_project(project_id: str, changes: dict) -> dict | None:
    project = load_project(project_id)
    if project is None:
        return None
    for key in ("title", "query", "notes"):
        if key in changes and isinstance(changes[key], str):
            project[key] = changes[key]
    return save_project(project)


def add_finding(project_id: str, title: str, content: str) -> dict | None:
    project = load_project(project_id)
    if project is None:
        return None
    finding = {
        "id": uuid.uuid4().hex,
        "title": title or "Finding",
        "content": content,
        "created_at": _now(),
    }
    project["findings"].append(finding)
    project["timeline"].append(
        {"at": _now(), "type": "finding", "text": f"Finding added: {finding['title']}"}
    )
    save_project(project)
    return finding


def _stored_sources(items: list) -> list[Source]:
    """Rebuild :class:`Source` objects from stored / client-sent dicts.

    Unlike ``sources_from_collected`` (raw web-tool output) this keeps
    document sources (``file`` without ``url``) plus their kind and score, so
    saving a document-mode answer doesn't silently drop its citations.
    """
    out: list[Source] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        file = str(item.get("file") or "").strip()
        if not url and not file:
            continue
        try:
            score = float(item.get("score") or 0.0)
        except (TypeError, ValueError):
            score = 0.0
        out.append(
            Source(
                marker=0,
                title=str(item.get("title") or url or file).strip(),
                kind=str(item.get("kind") or ("web" if url else "document")),
                url=url,
                file=file,
                section=str(item.get("section") or "").strip(),
                snippet=str(item.get("snippet") or "").strip()[:600],
                content=str(item.get("content") or "").strip()[:4000],
                score=score,
            )
        )
    return out


def add_sources(project_id: str, raw_sources: list[dict]) -> dict | None:
    project = load_project(project_id)
    if project is None:
        return None
    existing = _stored_sources(project.get("sources", []))
    incoming = _stored_sources(raw_sources)
    merged = dedupe_sources(existing + incoming)
    project["sources"] = [s.to_dict() for s in merged]
    added = len(merged) - len(existing)
    if added > 0:
        project["timeline"].append(
            {"at": _now(), "type": "sources", "text": f"{added} new source(s) added"}
        )
    save_project(project)
    return project


def add_report(project_id: str, query: str, report: str) -> dict | None:
    project = load_project(project_id)
    if project is None:
        return None
    project["reports"].append(
        {"id": uuid.uuid4().hex, "query": query, "report": report, "created_at": _now()}
    )
    project["timeline"].append({"at": _now(), "type": "report", "text": "Research report saved"})
    save_project(project)
    return project


def _title_from_query(query: str, limit: int = 80) -> str:
    """A readable project title from the first line of a research query."""
    clean = re.sub(r"\s+", " ", str(query or "")).strip().strip("\"'`")
    clean = re.sub(r"^(please\s+)?(research|investigate|explain|find out about)\s+", "", clean, flags=re.I)
    if not clean:
        return "Untitled Research"
    if len(clean) <= limit:
        return clean
    cut = clean[:limit]
    space = cut.rfind(" ")
    return (cut[:space] if space > 40 else cut).rstrip(" ,;:.") + "…"


def record_research_run(
    query: str,
    report: str,
    *,
    title: str = "",
    findings: list[dict] | None = None,
    sources: list[dict] | None = None,
    plan: list[dict] | None = None,
    timings: dict | None = None,
    usage: dict | None = None,
) -> dict:
    """Persist one deep-research run as a project.

    The run becomes a durable research workspace: the report, one finding per
    research agent, the deduplicated source library, the plan and the run
    timeline all live in a single project JSON file. Returns the saved project.
    """
    clean_query = str(query or "").strip()
    project = create_project(str(title or "").strip() or _title_from_query(clean_query), clean_query)

    if plan:
        project["plan"] = [dict(item) for item in plan if isinstance(item, dict)]
        project["timeline"].append(
            {"at": _now(), "type": "plan", "text": f"{len(project['plan'])} research sub-topic(s) planned"}
        )
    if timings:
        project["timings"] = {
            str(key): round(float(value), 3)
            for key, value in timings.items()
            if isinstance(value, (int, float))
        }
    if usage:
        project["usage"] = usage

    for index, item in enumerate(findings or []):
        if not isinstance(item, dict):
            continue
        structured = item.get("findings")
        if isinstance(structured, list) and structured:
            lines = []
            for finding in structured:
                if not isinstance(finding, dict):
                    continue
                claim = str(finding.get("claim") or "").strip()
                if not claim:
                    continue
                source_id = str(finding.get("source_id") or "").strip()
                confidence = str(finding.get("confidence") or "").strip()
                suffix = f" [{source_id}]" if source_id else ""
                if confidence:
                    suffix += f" ({confidence} confidence)"
                lines.append(f"- {claim}{suffix}")
            content = "\n".join(lines)
        else:
            content = str(item.get("output") or item.get("content") or "").strip()
        if not content:
            continue
        finding = {
            "id": uuid.uuid4().hex,
            "title": str(item.get("title") or f"Finding {index + 1}").strip()[:160],
            "content": content[:20000],
            "research_question": str(item.get("research_question") or "").strip()[:1000],
            "subtopic_id": item.get("subtopic_id", index + 1),
            "created_at": _now(),
        }
        project["findings"].append(finding)
    if project["findings"]:
        project["timeline"].append(
            {"at": _now(), "type": "finding", "text": f"{len(project['findings'])} finding(s) recorded"}
        )

    if sources:
        existing = _stored_sources(project.get("sources", []))
        merged = dedupe_sources(existing + _stored_sources(sources))
        project["sources"] = [source.to_dict() for source in merged]
        if project["sources"]:
            project["timeline"].append(
                {"at": _now(), "type": "sources", "text": f"{len(project['sources'])} source(s) collected"}
            )

    clean_report = str(report or "").strip()
    if clean_report:
        project["reports"].append(
            {"id": uuid.uuid4().hex, "query": clean_query, "report": clean_report, "created_at": _now()}
        )
        project["timeline"].append(
            {"at": _now(), "type": "report", "text": "Research report saved"}
        )

    return save_project(project)
