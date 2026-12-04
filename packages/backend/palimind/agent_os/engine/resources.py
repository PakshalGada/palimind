"""Per-run process resource sampling.

Token usage describes what a model consumed; these samples describe what the
run cost the machine.  The default reader uses process CPU time and RSS and
falls back to ``resource``/``/proc`` so it works without extra dependencies.
"""

from __future__ import annotations

import time
from typing import Any, Callable

_PROCESS: Any = None


def _current_memory_kb() -> int:
    global _PROCESS
    try:
        import psutil  # type: ignore[import-untyped]

        if _PROCESS is None:
            _PROCESS = psutil.Process()
        return int(_PROCESS.memory_info().rss / 1024)
    except Exception:  # noqa: BLE001 - psutil is optional
        pass
    try:
        with open("/proc/self/status", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    try:
        import resource
        import sys

        value = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        # macOS reports bytes; Linux and the BSDs report kibibytes.
        return value // 1024 if sys.platform == "darwin" else value
    except Exception:  # noqa: BLE001 - no resource module on Windows
        return 0


def read_process_resources() -> dict[str, int]:
    """Return cumulative process CPU milliseconds and current RSS kilobytes."""
    return {
        "cpu_ms": int(time.process_time() * 1000),
        "memory_kb": _current_memory_kb(),
    }


class RunResourceSampler:
    """Sample CPU and memory around one run and report the deltas at the end."""

    def __init__(self, reader: Callable[[], dict[str, int]] | None = None) -> None:
        self._reader = reader or read_process_resources
        self._started = False
        self._start_cpu = 0
        self._last_cpu = 0
        self._peak_memory = 0

    def _read(self) -> tuple[int, int]:
        try:
            sample = self._reader() or {}
        except Exception:  # noqa: BLE001 - sampling must never fail a run
            return self._last_cpu, self._peak_memory
        try:
            cpu = max(0, int(sample.get("cpu_ms") or 0))
        except (TypeError, ValueError):
            cpu = self._last_cpu
        try:
            memory = max(0, int(sample.get("memory_kb") or 0))
        except (TypeError, ValueError):
            memory = self._peak_memory
        return cpu, memory

    def start(self) -> None:
        cpu, memory = self._read()
        self._start_cpu = cpu
        self._last_cpu = cpu
        self._peak_memory = memory
        self._started = True

    def sample(self) -> None:
        if not self._started:
            return
        cpu, memory = self._read()
        self._last_cpu = cpu
        self._peak_memory = max(self._peak_memory, memory)

    def stop(self) -> dict[str, int]:
        if not self._started:
            return {}
        self.sample()
        self._started = False
        return {
            "cpu_ms": int(max(0, self._last_cpu - self._start_cpu)),
            "peak_memory_kb": int(self._peak_memory),
        }


def new_sampler() -> RunResourceSampler:
    return RunResourceSampler()


__all__ = ["RunResourceSampler", "new_sampler", "read_process_resources"]
