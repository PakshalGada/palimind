"""Shared research state: source registry and query log.

The registry is the single place that assigns stable citation IDs. Parallel
subagents may discover the same URL at the same time; ``register`` normalizes
the URL and returns the existing ID so citations survive synthesis.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "dclid",
    "mc_cid",
    "mc_eid",
    "igshid",
    "ref",
    "ref_src",
    "source",
}
_TRACKING_PREFIXES = ("utm_",)
_WS_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")


def normalize_url(url: str) -> str:
    """Canonical URL used for dedupe (not for display)."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw.lower()
    scheme = (parts.scheme or "https").lower()
    host = (parts.netloc or "").lower()
    if host.startswith("www."):
        host = host[4:]
    path = parts.path or "/"
    if path != "/":
        path = path.rstrip("/")
    query_pairs = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        lower = key.lower()
        if lower in _TRACKING_PARAMS or any(lower.startswith(p) for p in _TRACKING_PREFIXES):
            continue
        query_pairs.append((key, value))
    query_pairs.sort()
    return urlunsplit((scheme, host, path, urlencode(query_pairs), ""))


def normalize_query(query: str) -> str:
    """Order-insensitive query key so reordered duplicates are caught."""
    text = _NON_ALNUM_RE.sub(" ", str(query or "").lower())
    tokens = sorted({token for token in _WS_RE.split(text) if len(token) > 1})
    return " ".join(tokens)


@dataclass
class SourceRecord:
    id: str
    url: str
    title: str = ""
    publisher: str = ""
    date: str = ""
    type: str = "secondary"
    snippet: str = ""
    content: str = ""
    origin: str = ""
    score: float = 0.0

    def to_dict(self, *, include_content: bool = False) -> dict:
        data = {
            "id": self.id,
            "url": self.url,
            "title": self.title or self.url,
            "publisher": self.publisher,
            "date": self.date,
            "type": self.type,
            "snippet": self.snippet,
            "origin": self.origin,
            "score": self.score,
        }
        if include_content:
            data["content"] = self.content
        return data

    def catalog_line(self) -> str:
        meta = " | ".join(
            part
            for part in (
                self.publisher,
                self.date,
                self.type,
                f"score={self.score:.2f}" if self.score else "",
            )
            if part
        )
        snippet = _WS_RE.sub(" ", self.snippet or self.content)[:320]
        line = f"[{self.id}] {self.title or self.url}"
        if meta:
            line += f" ({meta})"
        line += f"\n    {self.url}"
        if snippet:
            line += f"\n    {snippet}"
        return line


@dataclass
class SourceRegistry:
    """Thread-safe source store with stable IDs (``s1``, ``s2``, ...)."""

    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _by_key: dict[str, SourceRecord] = field(default_factory=dict, repr=False)
    _order: list[str] = field(default_factory=list, repr=False)  # dict keys, in order
    _next: int = 1

    def __len__(self) -> int:
        with self._lock:
            return len(self._order)

    def register(
        self,
        *,
        url: str = "",
        title: str = "",
        publisher: str = "",
        date: str = "",
        type: str = "secondary",
        snippet: str = "",
        content: str = "",
        origin: str = "",
        score: float = 0.0,
    ) -> str:
        key = normalize_url(url) or f"local::{normalize_query(title)}"
        with self._lock:
            existing = self._by_key.get(key)
            if existing is not None:
                # Keep the richest metadata; never replace a long fetched body
                # with a short snippet.
                existing.title = existing.title or title
                existing.publisher = existing.publisher or publisher
                existing.date = existing.date or date
                existing.snippet = existing.snippet or snippet
                if len(content) > len(existing.content):
                    existing.content = content
                existing.type = existing.type or type
                existing.score = max(existing.score, score)
                return existing.id
            source_id = f"s{self._next}"
            self._next += 1
            if score <= 0 and url:
                try:
                    from palimind.generative.citation import Source
                    from palimind.research.sources import score_source

                    score = score_source(
                        Source(
                            marker=0,
                            title=str(title or ""),
                            kind="web",
                            url=str(url or ""),
                            snippet=str(snippet or "")[:600],
                            content=str(content or "")[:4000],
                        )
                    )
                except Exception:
                    score = 0.0
            record = SourceRecord(
                id=source_id,
                url=str(url or "").strip(),
                title=str(title or "").strip(),
                publisher=str(publisher or "").strip(),
                date=str(date or "").strip(),
                type=str(type or "secondary").strip().lower() or "secondary",
                snippet=str(snippet or "").strip()[:1200],
                content=str(content or "").strip(),
                origin=str(origin or "").strip(),
                score=float(score or 0.0),
            )
            self._by_key[key] = record
            self._order.append(key)
            return source_id

    def register_many(self, sources: list[dict], *, origin: str = "") -> dict[str, str]:
        """Register source dicts, returning ``{provided_id_or_url: stable_id}``."""
        mapping: dict[str, str] = {}
        for source in sources:
            if not isinstance(source, dict):
                continue
            stable = self.register(
                url=str(source.get("url") or ""),
                title=str(source.get("title") or ""),
                publisher=str(source.get("publisher") or ""),
                date=str(source.get("date") or ""),
                type=str(source.get("type") or "secondary"),
                snippet=str(source.get("snippet") or source.get("evidence") or ""),
                content=str(source.get("content") or ""),
                origin=str(source.get("origin") or origin),
                score=float(source.get("score") or 0.0),
            )
            provided = str(source.get("id") or "")
            if provided:
                mapping[provided] = stable
            if source.get("url"):
                mapping[str(source["url"])] = stable
        return mapping

    def get(self, source_id: str) -> SourceRecord | None:
        with self._lock:
            return self._by_key.get(normalize_url(source_id)) or next(
                (record for record in self._by_key.values() if record.id == source_id),
                None,
            )

    def all(self) -> list[SourceRecord]:
        with self._lock:
            return [self._by_key[key] for key in self._order]

    def ids(self) -> list[str]:
        with self._lock:
            return [self._by_key[key].id for key in self._order]

    def catalog(self, *, limit: int = 60, include_content: bool = False) -> str:
        records = self.all()[:limit]
        if not records:
            return "(no sources registered yet)"
        return "\n".join(
            record.catalog_line() if not include_content else _content_line(record)
            for record in records
        )

    def compact(self, *, include_content: bool = False) -> list[dict]:
        return [record.to_dict(include_content=include_content) for record in self.all()]


def _content_line(record: SourceRecord) -> str:
    body = _WS_RE.sub(" ", record.content or record.snippet)[:900]
    return f"{record.catalog_line()}\n    Excerpt: {body}"


@dataclass
class QueryLog:
    """Deduplicates search queries across concurrent subagents."""

    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _seen: dict[str, str] = field(default_factory=dict, repr=False)

    def __len__(self) -> int:
        with self._lock:
            return len(self._seen)

    def should_run(self, query: str) -> bool:
        key = normalize_query(query)
        if not key:
            return False
        with self._lock:
            return key not in self._seen

    def mark(self, query: str, *, agent: str = "") -> bool:
        key = normalize_query(query)
        if not key:
            return False
        with self._lock:
            if key in self._seen:
                return False
            self._seen[key] = agent
            return True

    def mark_if_new(self, query: str, *, agent: str = "") -> bool:
        return self.mark(query, agent=agent)

    def as_list(self) -> list[dict]:
        with self._lock:
            return [{"query": key, "agent": agent} for key, agent in self._seen.items()]
