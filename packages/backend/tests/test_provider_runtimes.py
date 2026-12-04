"""Provider runtime detection, version checks and explicit updates."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.agent_os.services import runtime_updates


class FakeExec:
    """Deterministic replacement for PATH lookup and subprocess execution."""

    def __init__(
        self,
        installed: set[str],
        versions: dict[str, list[str]] | None = None,
    ) -> None:
        self.installed = installed
        self.versions = {key: list(value) for key, value in (versions or {}).items()}
        self.calls: list[list[str]] = []

    def which(self, command: str) -> str | None:
        return f"/fake/{command}" if command in self.installed else None

    def runner(self, args: list[str], *, timeout: float = 60.0) -> dict[str, object]:
        self.calls.append(list(args))
        if args and args[-1] == "--version":
            name = Path(args[0]).name
            sequence = self.versions.get(name) or [""]
            output = sequence.pop(0) if len(sequence) > 1 else sequence[0]
            return {"code": 0, "stdout": output, "stderr": ""}
        return {"code": 0, "stdout": "installed", "stderr": ""}


def test_status_reports_installed_missing_and_versions() -> None:
    fake = FakeExec({"codex"}, {"codex": ["codex-cli 0.42.1"]})
    rows = runtime_updates.status(
        which=fake.which,
        runner=fake.runner,
        env={
            "PALIMIND_CODEX_COMMAND": "codex",
            "PALIMIND_CLAUDE_COMMAND": "claude",
        },
    )
    by_id = {row["id"]: row for row in rows}
    assert by_id["codex"]["installed"] is True
    assert by_id["codex"]["version"] == "0.42.1"
    assert by_id["codex"]["healthy"] is True
    assert by_id["codex"]["version_ok"] is True
    assert by_id["codex"]["update_supported"] is True
    assert by_id["claude"]["installed"] is False
    assert "not found" in by_id["claude"]["error"]
    assert by_id["grok"]["installed"] is False
    assert "PALIMIND_GROK_COMMAND" in by_id["grok"]["error"]


def test_probe_checks_minimum_version_and_health() -> None:
    fake = FakeExec({"codex"}, {"codex": ["codex-cli 0.42.0"]})
    below = runtime_updates.probe(
        "codex",
        which=fake.which,
        runner=fake.runner,
        env={
            "PALIMIND_CODEX_COMMAND": "codex",
            "PALIMIND_CODEX_MIN_VERSION": "1.0.0",
        },
    )
    assert below["healthy"] is True
    assert below["version_ok"] is False
    assert "below required 1.0.0" in below["error"]

    at_least = runtime_updates.probe(
        "codex",
        which=fake.which,
        runner=fake.runner,
        env={
            "PALIMIND_CODEX_COMMAND": "codex",
            "PALIMIND_CODEX_MIN_VERSION": "0.40.0",
        },
    )
    assert at_least["version_ok"] is True
    assert at_least["error"] == ""

    # A short version such as 0.42 compares equal to 0.42.0.
    short = runtime_updates.probe(
        "codex",
        which=fake.which,
        runner=lambda *a, **k: {"code": 0, "stdout": "0.42", "stderr": ""},
        env={
            "PALIMIND_CODEX_COMMAND": "codex",
            "PALIMIND_CODEX_MIN_VERSION": "0.42.0",
        },
    )
    assert short["version_ok"] is True


def test_probe_marks_nonzero_or_silent_runtime_unhealthy() -> None:
    def failing(args: list[str], *, timeout: float = 60.0) -> dict[str, object]:
        return {"code": 2, "stdout": "", "stderr": "boom"}

    failed = runtime_updates.probe(
        "codex", which=lambda _cmd: "/fake/codex", runner=failing, env={}
    )
    assert failed["healthy"] is False
    assert failed["error"] == "boom"

    def silent(args: list[str], *, timeout: float = 60.0) -> dict[str, object]:
        return {"code": 0, "stdout": "", "stderr": ""}

    empty = runtime_updates.probe(
        "codex", which=lambda _cmd: "/fake/codex", runner=silent, env={}
    )
    assert empty["healthy"] is False
    assert "no output" in empty["error"]


def test_update_dry_run_plans_without_executing_the_update() -> None:
    fake = FakeExec({"codex"}, {"codex": ["0.42.0"]})
    result = runtime_updates.update(
        "codex",
        dry_run=True,
        which=fake.which,
        runner=fake.runner,
        env={"PALIMIND_CODEX_COMMAND": "codex"},
    )
    assert result["status"] == "planned"
    assert result["command"] == "npm install -g @openai/codex@latest"
    assert result["before"]["version"] == "0.42.0"
    assert result["after"] is None
    assert all("npm" not in call for call in fake.calls)


def test_update_requires_explicit_enablement() -> None:
    fake = FakeExec({"codex"}, {"codex": ["0.42.0"]})
    with pytest.raises(PermissionError, match="PALIMIND_ALLOW_RUNTIME_UPDATES"):
        runtime_updates.update(
            "codex",
            dry_run=False,
            which=fake.which,
            runner=fake.runner,
            env={"PALIMIND_CODEX_COMMAND": "codex"},
        )


def test_update_runs_fixed_command_and_validates_new_version() -> None:
    fake = FakeExec({"codex"}, {"codex": ["0.42.0", "0.43.0"]})
    result = runtime_updates.update(
        "codex",
        dry_run=False,
        which=fake.which,
        runner=fake.runner,
        env={
            "PALIMIND_CODEX_COMMAND": "codex",
            "PALIMIND_ALLOW_RUNTIME_UPDATES": "1",
        },
    )
    assert result["status"] == "updated"
    assert result["before"]["version"] == "0.42.0"
    assert result["after"]["version"] == "0.43.0"
    assert result["after"]["healthy"] is True
    assert result["exit_code"] == 0
    assert fake.calls[1] == ["npm", "install", "-g", "@openai/codex@latest"]


def test_manual_runtime_returns_instructions_without_guessing() -> None:
    fake = FakeExec({"grok"}, {"grok": ["grok 1.0.0"]})
    result = runtime_updates.update(
        "grok",
        dry_run=False,
        which=fake.which,
        runner=fake.runner,
        env={"PALIMIND_GROK_COMMAND": "grok"},
    )
    assert result["status"] == "manual"
    assert "PALIMIND_GROK_UPDATE_COMMAND" in result["instructions"]
    assert result["command"] == ""
    assert len(fake.calls) == 1


def test_unknown_runtime_is_rejected() -> None:
    with pytest.raises(KeyError):
        runtime_updates.probe("does-not-exist")


def test_runtime_api_routes_and_permissions(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    original_update = runtime_updates.update
    sample = {
        "id": "codex",
        "installed": True,
        "healthy": True,
        "version": "0.42.0",
        "version_ok": True,
    }
    monkeypatch.setattr(runtime_updates, "status", lambda: [sample])
    monkeypatch.setattr(
        runtime_updates,
        "update",
        lambda provider_id, dry_run=True: {
            "id": provider_id,
            "status": "planned" if dry_run else "updated",
            "before": sample,
        },
    )
    with TestClient(server.app) as client:
        listed = client.get("/api/v2/providers/runtimes")
        assert listed.status_code == 200
        assert listed.json()["runtimes"][0]["id"] == "codex"

        planned = client.post("/api/v2/providers/runtimes/codex/update", json={})
        assert planned.status_code == 200
        assert planned.json()["result"]["status"] == "planned"

        def deny(provider_id: str, dry_run: bool = True) -> dict[str, object]:
            raise PermissionError("Runtime updates are disabled.")

        monkeypatch.setattr(runtime_updates, "update", deny)
        blocked = client.post(
            "/api/v2/providers/runtimes/codex/update", json={"dry_run": False}
        )
        assert blocked.status_code == 403

    monkeypatch.setattr(runtime_updates, "update", original_update)
    with TestClient(server.app) as client:
        missing = client.post(
            "/api/v2/providers/runtimes/nope/update", json={"dry_run": True}
        )
        assert missing.status_code == 404
