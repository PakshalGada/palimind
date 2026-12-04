"""Instance transfer: staged preview, remote pull/push, validation and rollback."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest

from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import transfer
from palimind.agent_os.store import schema
from palimind.agents import agent_archive
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")
    state_store._initialised.clear()
    schema.reset_for_tests()
    yield
    schema.reset_for_tests()
    state_store._initialised.clear()


def _agent(name: str = "transfer-agent"):
    return agent_service.create_agent(
        {
            "name": name,
            "display_name": name.title(),
            "role": "Researcher",
            "description": "Transfers between instances",
            "model": {
                "provider": "fake",
                "model": "fake-large",
                "account_id": "acct_secret",
            },
            "capabilities": {"tool_packs": ["custom"]},
        }
    )


def _names() -> set[str]:
    return {str(item["name"]) for item in agent_service.list_agents(include_archived=True)}


def _with_secrets(payload: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        manifest = json.loads(archive.read("palimind-import.json"))
    profile = manifest["agents"][0]["profile"]
    profile["model"]["api_key"] = "sk-should-not-travel"
    profile["capabilities"]["token"] = "cap-secret"
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("palimind-import.json", json.dumps(manifest))
    return out.getvalue()


def test_preview_reports_conflicts_and_strips_secrets_without_creating() -> None:
    source = _agent("shared-agent")
    payload = _with_secrets(agent_archive.export_agents([source.id]))
    before = _names()

    preview = agent_archive.preview_import(payload, conflict="rename")
    assert preview["count"] == 1
    assert preview["format"] == agent_archive.FORMAT
    assert preview["agents"][0]["action"] == "renamed"
    assert preview["agents"][0]["target_name"] == "shared-agent-copy"
    assert preview["agents"][0]["secrets_removed"] == 2
    assert _names() == before

    skipped = agent_archive.preview_import(payload, conflict="skip")
    assert skipped["agents"][0]["action"] == "skipped"

    imported = agent_archive.import_agents(payload, conflict="rename")
    assert imported["results"][0]["name"] == "shared-agent-copy"
    assert _names() == before | {"shared-agent-copy"}
    created = agent_service.list_agents(include_archived=True)
    copied = next(item for item in created if item["name"] == "shared-agent-copy")
    assert "sk-should-not-travel" not in json.dumps(copied)
    assert "cap-secret" not in json.dumps(copied)


def test_pull_validates_remote_archive_and_previews_before_import() -> None:
    source = _agent("pulled-agent")
    payload = agent_archive.export_agents([source.id])
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.headers["authorization"] == "Bearer remote-token"
        assert request.url.path == "/api/v2/agents/export"
        return httpx.Response(200, content=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        preview = transfer.pull(
            "http://127.0.0.1:9123",
            "remote-token",
            dry_run=True,
            client=client,
        )
        assert preview["status"] == "preview"
        assert preview["remote"] == "http://127.0.0.1:9123/api/v2"
        assert preview["preview"]["agents"][0]["action"] == "renamed"
        assert "pulled-agent-copy" not in _names()

        result = transfer.pull(
            "http://127.0.0.1:9123/api/v2",
            "remote-token",
            dry_run=False,
            client=client,
        )
        assert result["status"] == "imported"
        assert result["result"]["results"][0]["name"] == "pulled-agent-copy"
    finally:
        client.close()


def test_push_uploads_archive_and_returns_remote_result() -> None:
    source = _agent("pushed-agent")
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["conflict"] = request.url.params.get("conflict")
        seen["auth"] = request.headers["authorization"]
        seen["content"] = request.content
        return httpx.Response(201, json={"results": [{"name": "pushed-agent"}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        result = transfer.push(
            "http://127.0.0.1:9123",
            "remote-token",
            agent_ids=[source.id],
            conflict="rename",
            client=client,
        )
    finally:
        client.close()

    assert result["status"] == "pushed"
    assert result["result"]["results"][0]["name"] == "pushed-agent"
    assert seen["path"] == "/api/v2/agents/import"
    assert seen["conflict"] == "rename"
    assert seen["auth"] == "Bearer remote-token"
    with zipfile.ZipFile(io.BytesIO(seen["content"])) as archive:  # type: ignore[arg-type]
        manifest = json.loads(archive.read("palimind-import.json"))
    assert manifest["agents"][0]["profile"]["name"] == "pushed-agent"


def test_transfer_rejects_unsafe_remote_targets_and_missing_tokens() -> None:
    with pytest.raises(transfer.TransferError, match="metadata"):
        transfer.pull("http://169.254.169.254", "token")
    with pytest.raises(transfer.TransferError, match="http or https"):
        transfer.pull("file:///tmp/agents.zip", "token")
    with pytest.raises(transfer.TransferError, match="token"):
        transfer.pull("http://127.0.0.1:8000", "")
    with pytest.raises(transfer.TransferError, match="choose at least one"):
        transfer.push("http://127.0.0.1:8000", "token", agent_ids=[])


def test_preview_and_transfer_api_routes(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    import palimind.api_server as server

    source = _agent("api-transfer-agent")
    payload = agent_archive.export_agents([source.id])

    with TestClient(server.app) as client:
        preview = client.post(
            "/api/v2/agents/import/preview",
            content=payload,
            headers={"Content-Type": "application/zip"},
        )
        assert preview.status_code == 200
        assert preview.json()["agents"][0]["name"] == "api-transfer-agent"

        bad = client.post(
            "/api/v2/agents/import/preview",
            content=b"not-a-zip",
            headers={"Content-Type": "application/zip"},
        )
        assert bad.status_code == 400

        monkeypatch.setattr(
            transfer,
            "pull",
            lambda *args, **kwargs: {"status": "preview", "preview": {"count": 1}},
        )
        pulled = client.post(
            "/api/v2/agents/transfer/pull",
            json={
                "url": "http://127.0.0.1:9000",
                "token": "remote-token",
                "dry_run": True,
            },
        )
        assert pulled.status_code == 200
        assert pulled.json()["preview"]["count"] == 1

        def fail(*args: object, **kwargs: object) -> None:
            raise transfer.TransferError("nope")

        monkeypatch.setattr(transfer, "push", fail)
        pushed = client.post(
            "/api/v2/agents/transfer/push",
            json={
                "url": "http://127.0.0.1:9000",
                "token": "remote-token",
                "agent_ids": [source.id],
            },
        )
        assert pushed.status_code == 400
