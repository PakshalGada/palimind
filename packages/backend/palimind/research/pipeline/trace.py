"""Per-run observability for the research pipeline.

Every agent, query, fetched URL, token count, latency and estimated cost is
recorded in memory. When ``PALIMIND_DR_TRACE_DIR`` is set the trace is also
appended as one JSONL file per run for offline inspection.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from palimind.agents.pricing import estimate_cost_usd, normalize_usage
from palimind.settings import DR_TRACE_DIR

_DROP_KEYS = {"content", "full_text", "result"}


def _compact(value: Any, depth: int = 0) -> Any:
    """Keep trace entries bounded; raw page bodies belong in the registry."""
    if depth > 3:
        return "..."
    if isinstance(value, str):
        return value[:600]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        return {
            str(key): _compact(item, depth + 1)
            for key, item in value.items()
            if str(key) not in _DROP_KEYS
        }
    if isinstance(value, (list, tuple)):
        return [_compact(item, depth + 1) for item in value[:20]]
    return str(value)[:300]


@dataclass
class RunTrace:
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    started_at: float = field(default_factory=time.time)
    events: list[dict] = field(default_factory=list, repr=False)
    queries: list[str] = field(default_factory=list, repr=False)
    urls: list[str] = field(default_factory=list, repr=False)
    stages: dict[str, float] = field(default_factory=dict)
    usage: dict[str, dict] = field(default_factory=dict, repr=False)
    prompt_versions: dict[str, dict] = field(default_factory=dict, repr=False)
    errors: list[str] = field(default_factory=list, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def event(self, event_type: str, **payload: Any) -> dict:
        record = {
            "at": round(time.time() - self.started_at, 4),
            "type": event_type,
            **_compact(payload),
        }
        with self._lock:
            self.events.append(record)
        return record

    def query(self, query: str) -> None:
        with self._lock:
            if query and query not in self.queries:
                self.queries.append(query)

    def url(self, url: str) -> None:
        with self._lock:
            if url and url not in self.urls:
                self.urls.append(url)

    def stage(self, name: str, seconds: float) -> None:
        with self._lock:
            self.stages[name] = round(float(seconds), 4)

    def capture_usage(self, stage: str, result: dict | None) -> dict[str, int]:
        usage = normalize_usage((result or {}).get("usage"))
        with self._lock:
            self.usage[stage] = usage
        return usage

    def error(self, message: str) -> None:
        with self._lock:
            self.errors.append(str(message)[:1000])

    @property
    def total_tokens(self) -> int:
        with self._lock:
            return sum(
                int(item.get("prompt_tokens", 0)) + int(item.get("completion_tokens", 0))
                for item in self.usage.values()
            )

    @property
    def estimated_cost_usd(self) -> float:
        with self._lock:
            return round(sum(estimate_cost_usd(item) for item in self.usage.values()), 6)

    def to_dict(self) -> dict:
        with self._lock:
            return {
                "run_id": self.run_id,
                "started_at": self.started_at,
                "events": list(self.events),
                "queries": list(self.queries),
                "urls": list(self.urls),
                "stages": dict(self.stages),
                "usage": {key: dict(value) for key, value in self.usage.items()},
                "prompt_versions": dict(self.prompt_versions),
                "errors": list(self.errors),
                "total_tokens": self.total_tokens,
                "estimated_cost_usd": self.estimated_cost_usd,
            }

    def persist(self) -> str:
        """Append the trace as JSONL; returns the path ('' when disabled)."""
        if not DR_TRACE_DIR:
            return ""
        directory = Path(DR_TRACE_DIR).expanduser()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"research-{self.run_id}.jsonl"
        try:
            path.write_text(
                json.dumps(self.to_dict(), ensure_ascii=False) + "\n", encoding="utf-8"
            )
        except Exception:
            return ""
        return str(path)
