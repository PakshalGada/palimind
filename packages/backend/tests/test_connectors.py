"""Connector boundary tests: GitHub, 1Password and Bitwarden."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.agents import connectors


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    yield


def test_github_device_flow_and_token_status() -> None:
    transport = connectors.FakeHTTPTransport(
        {
            "device/code": {
                "device_code": "dev-1",
                "user_code": "ABCD-EFGH",
                "verification_uri": "https://github.com/login/device",
                "expires_in": 900,
                "interval": 5,
            },
            "access_token": {"access_token": "ghp_verysecret123456", "scope": "repo"},
        }
    )
    github = connectors.GitHubConnector(transport=transport, client_id="client-id")
    start = github.device_start()
    assert start["user_code"] == "ABCD-EFGH"
    assert start["verification_uri"].startswith("https://github.com/")

    polled = github.device_poll("dev-1")
    assert polled["connected"] is True
    status = github.status()
    assert status["connected"] is True
    assert "ghp_verysecret" not in str(status)
    assert status["token_hint"].endswith("3456")
    assert transport.calls[0][1].endswith("/login/device/code")


def test_github_pending_and_installation_token() -> None:
    transport = connectors.FakeHTTPTransport(
        {
            "login/oauth/access_token": {"error": "authorization_pending"},
            "installations/42/access_tokens": {
                "token": "ghs_installtoken",
                "expires_at": "2026-01-01T00:00:00Z",
                "permissions": {"contents": "write"},
            },
        }
    )
    github = connectors.GitHubConnector(transport=transport, client_id="client-id")
    pending = github.device_poll("dev-2")
    assert pending["pending"] is True
    assert pending["connected"] is False

    installed = github.installation_token(42, "app-jwt")
    assert installed["token"] == "ghs_installtoken"
    assert installed["permissions"]["contents"] == "write"


def test_onepassword_and_bitwarden_cli_boundaries() -> None:
    op_transport = connectors.FakeCLITransport(
        {
            "op --version": {"text": "2.30.0"},
            "op account": {"items": [{"url": "my.1password.com"}]},
            "op item list": {
                "items": [
                    {
                        "id": "op-1",
                        "title": "Example",
                        "username": "ada",
                        "urls": [{"href": "https://example.com"}],
                    }
                ]
            },
            "op item get": {"fields": [{"id": "password", "value": "secret"}]},
        }
    )
    op = connectors.OnePasswordConnector(transport=op_transport)
    assert op.status()["available"] is True
    assert op.list_logins("example.com")[0]["username"] == "ada"
    assert op.get_password("op-1") == "secret"
    assert "secret" not in str(op.list_logins())

    bw_transport = connectors.FakeCLITransport(
        {
            "bw status": {"status": "unlocked"},
            "bw list": {
                "items": [
                    {
                        "id": "bw-1",
                        "name": "Example",
                        "type": 1,
                        "login": {
                            "username": "ada",
                            "uris": [{"uri": "https://example.com"}],
                        },
                    }
                ]
            },
            "bw get": {"text": "secret"},
        }
    )
    bw = connectors.BitwardenConnector(transport=bw_transport)
    assert bw.status()["connected"] is True
    assert bw.list_logins("example")[0]["username"] == "ada"
    assert bw.get_password("bw-1") == "secret"


def test_browser_autofill_bridge_never_returns_the_password(monkeypatch) -> None:
    from palimind.agents import vault_tools

    op_transport = connectors.FakeCLITransport(
        {
            "op item list": {
                "items": [
                    {
                        "id": "op-1",
                        "title": "Example",
                        "username": "ada@example.com",
                        "urls": [{"href": "https://example.com"}],
                    }
                ]
            },
            "op item get": {"fields": [{"id": "password", "value": "op-secret-value"}]},
        }
    )
    bw_transport = connectors.FakeCLITransport(
        {
            "bw list": {
                "items": [
                    {
                        "id": "bw-1",
                        "name": "Example",
                        "type": 1,
                        "login": {
                            "username": "ada",
                            "uris": [{"uri": "https://example.com"}],
                        },
                    }
                ]
            },
            "bw get": {"text": "bw-secret-value"},
        }
    )
    monkeypatch.setattr(
        connectors,
        "registry",
        connectors.ConnectorRegistry(
            github=connectors.GitHubConnector(
                transport=connectors.FakeHTTPTransport(), client_id=""
            ),
            onepassword=connectors.OnePasswordConnector(transport=op_transport),
            bitwarden=connectors.BitwardenConnector(transport=bw_transport),
        ),
    )
    typed: list[tuple[int, str, bool]] = []

    def fake_type(ref: int, text: str, submit: bool = False) -> str:
        typed.append((ref, text, submit))
        return "Typed."

    monkeypatch.setattr("palimind.agents.tools.browser.tool.browser_type", fake_type)

    listed = vault_tools.browser_list_connector_logins("onepassword", "example.com")
    assert "ada@example.com" in listed
    assert "op-secret-value" not in listed

    filled = vault_tools.browser_fill_connector_login(
        "onepassword", "op-1", username_ref=1, password_ref=2, submit=True
    )
    assert "op-secret-value" not in filled
    assert (1, "ada@example.com", False) in typed
    assert (2, "op-secret-value", True) in typed

    filled_bw = vault_tools.browser_fill_connector_login(
        "bitwarden", "bw-1", username_ref=3, password_ref=4
    )
    assert "bw-secret-value" not in filled_bw
    assert (4, "bw-secret-value", False) in typed

    missing = vault_tools.browser_fill_connector_login(
        "bitwarden", "missing", password_ref=5
    )
    assert "not found" in missing


def test_connector_errors_redact_tokens() -> None:
    class Failing:
        def run(self, args, *, input_text=""):
            raise connectors.ConnectorError("bad token ghp_abcdefghijklmnop")

    status = connectors.BitwardenConnector(transport=Failing()).status()
    assert status["available"] is False
    assert "ghp_abcdefghijklmnop" not in status["error"]
    assert "ghp_…" in status["error"]


def test_connector_api_with_fake_transports(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PALIMIND_AUTH_DISABLED", "1")

    from fastapi.testclient import TestClient

    import palimind.api_server as server

    http = connectors.FakeHTTPTransport(
        {
            "device/code": {
                "device_code": "dev",
                "user_code": "CODE",
                "verification_uri": "https://github.com/login/device",
            },
            "access_token": {"access_token": "ghp_api_token_1234"},
            "search/repositories": {
                "items": [
                    {
                        "full_name": "ada/repo",
                        "html_url": "https://github.com/ada/repo",
                        "description": "demo",
                        "stargazers_count": 7,
                    }
                ]
            },
        }
    )
    op_cli = connectors.FakeCLITransport(
        {
            "op --version": {"text": "2.30.0"},
            "op account": {"items": [{"url": "my.1password.com"}]},
            "op item list": {
                "items": [
                    {
                        "id": "op-1",
                        "title": "Example",
                        "username": "ada",
                        "urls": [{"href": "https://example.com"}],
                    }
                ]
            },
        }
    )
    bw_cli = connectors.FakeCLITransport(
        {"bw status": {"status": "locked"}, "bw list": {"items": []}}
    )
    monkeypatch.setattr(
        connectors,
        "registry",
        connectors.ConnectorRegistry(
            github=connectors.GitHubConnector(transport=http, client_id="client-id"),
            onepassword=connectors.OnePasswordConnector(transport=op_cli),
            bitwarden=connectors.BitwardenConnector(transport=bw_cli),
        ),
    )

    with TestClient(server.app) as client:
        status = client.get("/api/connectors").json()
        assert {item["id"] for item in status["capabilities"]} == {
            "github",
            "onepassword",
            "bitwarden",
        }
        start = client.post("/api/connectors/github/device/start", json={})
        assert start.json()["user_code"] == "CODE"
        poll = client.post(
            "/api/connectors/github/device/poll", json={"device_code": "dev"}
        )
        assert poll.json()["connected"] is True

        repos = client.get("/api/connectors/github/search?q=demo").json()["repositories"]
        assert repos[0]["full_name"] == "ada/repo"
        logins = client.get("/api/connectors/onepassword/logins?site=example").json()["logins"]
        assert logins[0]["username"] == "ada"
        bw = client.get("/api/connectors/bitwarden/logins").json()["logins"]
        assert bw == []

        remote = client.get("/api/remote/v1/connectors")
        assert remote.status_code == 200
        assert {item["id"] for item in remote.json()["capabilities"]} == {
            "github",
            "onepassword",
            "bitwarden",
        }
        denied = client.get(
            "/api/remote/v1/connectors", headers={"X-PaliMind-Member": "bob"}
        )
        assert denied.status_code == 403
