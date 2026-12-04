"""Per-run CPU and peak-memory usage."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from palimind.agent_os.engine import resources
from palimind.agent_os.engine.loop import AgentEngine
from palimind.agent_os.engine.providers.fake import ScriptedProvider
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat, traces
from palimind.agent_os.services import usage as usage_service
from palimind.agent_os.store import schema
from palimind.agents.providers.base import ProviderEvent
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    state_store._initialised.clear()
    schema.reset_for_tests()
    chat.reset_for_tests()
    yield
    chat.reset_for_tests()
    schema.reset_for_tests()
    state_store._initialised.clear()


def _agent(name: str = "resource-agent"):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "model": {"provider": "fake", "model": "fake-large"},
            "capabilities": {"tool_packs": ["custom"]},
        }
    )


class ScriptedSampler(resources.RunResourceSampler):
    def __init__(self, samples: list[tuple[int, int]]) -> None:
        self._scripted = list(samples)
        self._last = samples[-1] if samples else (0, 0)

        def reader() -> dict[str, int]:
            if self._scripted:
                self._last = self._scripted.pop(0)
            return {"cpu_ms": self._last[0], "memory_kb": self._last[1]}

        super().__init__(reader=reader)


def test_sampler_reports_cpu_delta_and_peak_memory() -> None:
    sampler = ScriptedSampler([(100, 1000), (260, 8000), (300, 2000)])
    sampler.start()
    sampler.sample()
    result = sampler.stop()
    assert result == {"cpu_ms": 200, "peak_memory_kb": 8000}
    # Stopping twice reports nothing the second time.
    assert sampler.stop() == {}


def test_default_reader_returns_non_negative_ints() -> None:
    sample = resources.read_process_resources()
    assert isinstance(sample["cpu_ms"], int)
    assert isinstance(sample["memory_kb"], int)
    assert sample["cpu_ms"] >= 0
    assert sample["memory_kb"] >= 0


def test_run_records_resources_in_timeline_and_summary(tmp_path) -> None:
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    agent = _agent()
    sampler = ScriptedSampler([(100, 1000), (220, 4000)])
    provider = ScriptedProvider([[ProviderEvent("message", {"text": "done"})]])
    engine = AgentEngine(
        provider_factory=lambda _pid: provider,
        resource_sampler=lambda: sampler,
    )
    result = asyncio.run(chat.send_and_wait(agent.id, "hello", engine=engine))
    run = result["run"]

    assert run.usage["cpu_ms"] == 120
    assert run.usage["peak_memory_kb"] == 4000

    timeline = traces.timeline(run)
    assert timeline["usage"]["cpu_ms"] == 120
    assert timeline["usage"]["peak_memory_kb"] == 4000

    summary = usage_service.summary(agent)
    assert summary["usage"]["cpu_ms"] == 120
    assert summary["usage"]["peak_memory_kb"] == 4000

    with TestClient(server.app) as client:
        api = client.get(f"/api/v2/agents/{agent.id}/usage")
        assert api.status_code == 200
        usage = api.json()["usage"]
        assert usage["cpu_ms"] == 120
        assert usage["peak_memory_kb"] == 4000
