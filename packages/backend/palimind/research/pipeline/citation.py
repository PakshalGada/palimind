"""Render stable ``[sN]`` source IDs as numbered markers and a bibliography."""

from __future__ import annotations

import re
from typing import Any

_MARKER_RE = re.compile(r"\[s(\d+(?:\s*,\s*s\d+)*)\]")


def bibliography(records: list) -> str:
    lines = ["## Sources", ""]
    for index, record in enumerate(records, start=1):
        meta = ", ".join(part for part in (record.publisher, record.date) if part)
        title = record.title or record.url
        if record.url:
            lines.append(f"{index}. [{title}]({record.url})" + (f" — {meta}" if meta else ""))
        else:
            lines.append(f"{index}. {title}")
    return "\n".join(lines)


def finalize_citations(draft: str, records: list) -> tuple[str, dict[str, Any] | None]:
    """Map ``[sN]`` to ``[n]`` and build the citation payload."""
    if not records:
        return draft, None
    id_to_marker = {record.id: index for index, record in enumerate(records, start=1)}
    invalid_markers = [0]

    def replace_marker(match: re.Match[str]) -> str:
        mapped = [
            str(id_to_marker[f"s{number}"])
            for number in re.findall(r"\d+", match.group(1))
            if f"s{number}" in id_to_marker
        ]
        if not mapped:
            invalid_markers[0] += 1
            return "[?]"
        return "[" + ", ".join(mapped) + "]"

    text = _MARKER_RE.sub(replace_marker, draft)
    markers = sorted({int(value) for value in re.findall(r"\[(\d+)\]", text)})
    valid = {marker for marker in markers if 1 <= marker <= len(records)}
    citations = []
    for marker in sorted(valid):
        record = records[marker - 1]
        sentence = ""
        match = re.search(rf"([^.!?\n]{{0,400}}\[{marker}\])", text)
        if match:
            sentence = match.group(1).strip()[:400]
        citations.append(
            {
                "marker": marker,
                "source_id": record.id,
                "sentence": sentence,
                "score": record.score,
            }
        )
    source_list = bibliography(records)
    if not re.search(r"(?im)^#{1,6}\s*sources\b", text):
        text = f"{text.rstrip()}\n\n{source_list}"
    total_markers = len(markers) + invalid_markers[0]
    accuracy = (len(valid) / total_markers) if total_markers else 0.0
    sources = [
        {
            "marker": index,
            "id": record.id,
            "title": record.title or record.url,
            "kind": "web",
            "url": record.url,
            "snippet": record.snippet,
            "content": record.content[:4000],
            "score": record.score,
            "publisher": record.publisher,
            "date": record.date,
            "type": record.type,
        }
        for index, record in enumerate(records, start=1)
    ]
    return text, {
        "text": text,
        "citations": citations,
        "sources": sources,
        "bibliography": source_list,
        "accuracy": round(accuracy, 4),
        "coverage": round(len(valid) / max(1, len(records)), 4),
        "mean_score": round(
            sum(record.score for record in records) / max(1, len(records)), 4
        ),
        "cited_markers": sorted(valid),
    }
