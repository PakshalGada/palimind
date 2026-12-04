"""Bundled OAuth authorization-code + PKCE connector flow."""

from __future__ import annotations

import json
import stat
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from palimind.agents import oauth_connectors
from palimind.agents.connectors import ConnectorError, FakeHTTPTransport
from palimind.agents.oauth_connectors import OAuthManager


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))


def _manager(clock=None, env=None) -> tuple[OAuthManager, FakeHTTPTransport]:
    transport = FakeHTTPTransport(
        {
            "oauth2.googleapis.com/token": {
                "access_token": "access-token-1234",
                "refresh_token": "refresh-token-1",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "openid email",
            },
            "microsoftonline.com": {
                "access_token": "ms-token-5678",
                "refresh_token": "ms-refresh",
                "expires_in": 1800,
                "scope": "openid email",
            },
        }
    )
    base = {"PALIMIND_GOOGLE_CLIENT_ID": "public-client-id"}
    if env:
        base.update(env)
    return OAuthManager(transport=transport, env=base, clock=clock), transport


def test_start_builds_pkce_url_without_client_secret() -> None:
    manager, _ = _manager(clock=lambda: 1000.0)
    started = manager.start(
        "google", redirect_uri="http://127.0.0.1:8123/api/connectors/oauth/callback"
    )
    parsed = urlsplit(started["authorization_url"])
    query = parse_qs(parsed.query)
    assert parsed.netloc == "accounts.google.com"
    assert query["response_type"] == ["code"]
    assert query["client_id"] == ["public-client-id"]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["code_challenge"][0]) >= 43
    assert query["redirect_uri"] == [
        "http://127.0.0.1:8123/api/connectors/oauth/callback"
    ]
    assert query["state"] == [started["state"]]
    assert query["access_type"] == ["offline"]
    assert "client_secret" not in query
    assert started["expires_at"] == 1600.0


def test_finish_exchanges_verifier_stores_private_token_and_is_one_time() -> None:
    manager, transport = _manager(clock=lambda: 1000.0)
    started = manager.start("google")
    result = manager.finish("auth-code", started["state"])
    assert result["connected"] is True
    assert result["token_hint"] == "…1234"

    assert len(transport.calls) == 1
    method, url, payload = transport.calls[0]
    assert method == "FORM"
    assert url == "https://oauth2.googleapis.com/token"
    assert payload["grant_type"] == "authorization_code"
    assert payload["code"] == "auth-code"
    assert payload["client_id"] == "public-client-id"
    assert payload["redirect_uri"] == oauth_connectors.DEFAULT_REDIRECT_URI
    assert payload["code_verifier"]
    assert "client_secret" not in payload

    status = manager.status()[0]
    assert status["connected"] is True
    assert status["expired"] is False
    assert status["token_hint"] == "…1234"
    assert "access-token-1234" not in json.dumps(status)

    with pytest.raises(ConnectorError, match="already used"):
        manager.finish("auth-code", started["state"])


def test_token_file_is_private_and_never_returned() -> None:
    manager, _ = _manager(clock=lambda: 1000.0)
    started = manager.start("google")
    manager.finish("auth-code", started["state"])
    path = oauth_connectors._connector_dir() / "oauth-google.json"
    assert path.exists()
    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600
    stored = json.loads(path.read_text())
    assert stored["access_token"] == "access-token-1234"
    assert "access-token-1234" not in json.dumps(manager.status())


def test_expired_and_unknown_state_are_rejected() -> None:
    now = [1000.0]
    manager, _ = _manager(clock=lambda: now[0])
    started = manager.start("google")
    now[0] += 601.0
    with pytest.raises(ConnectorError, match="expired"):
        manager.finish("code", started["state"])
    with pytest.raises(ConnectorError, match="unknown"):
        manager.finish("code", "x" * 32)
    with pytest.raises(ConnectorError, match="invalid"):
        manager.finish("code", "../../etc/passwd")


def test_refresh_and_disconnect() -> None:
    manager, transport = _manager(clock=lambda: 1000.0)
    started = manager.start("google")
    manager.finish("auth-code", started["state"])
    transport.responses["oauth2.googleapis.com/token"] = {
        "access_token": "new-access-9999",
        "expires_in": 3600,
        "scope": "openid email",
    }
    refreshed = manager.refresh("google")
    assert refreshed["token_hint"] == "…9999"
    _, _, payload = transport.calls[-1]
    assert payload["grant_type"] == "refresh_token"
    assert payload["refresh_token"] == "refresh-token-1"
    assert "client_secret" not in payload

    assert manager.disconnect("google") is True
    assert manager.status()[0]["connected"] is False
    assert manager.disconnect("google") is False


def test_missing_client_id_and_generic_oidc_provider() -> None:
    manager = OAuthManager(transport=FakeHTTPTransport(), env={}, clock=lambda: 1000.0)
    with pytest.raises(ConnectorError, match="PALIMIND_GOOGLE_CLIENT_ID"):
        manager.start("google")

    generic = OAuthManager(
        transport=FakeHTTPTransport(),
        env={
            "PALIMIND_OAUTH_CLIENT_ID": "generic-client",
            "PALIMIND_OAUTH_AUTHORIZE_URL": "https://id.example/authorize",
            "PALIMIND_OAUTH_TOKEN_URL": "https://id.example/token",
            "PALIMIND_OAUTH_SCOPES": "openid profile",
        },
        clock=lambda: 1000.0,
    )
    started = generic.start("oidc")
    assert "id.example/authorize" in started["authorization_url"]
    assert "generic-client" in started["authorization_url"]
    assert "openid" in started["authorization_url"]


def test_callback_is_public_but_connector_status_needs_auth(monkeypatch) -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from palimind.api_routers.routers import connectors as connector_router
    from palimind.security import auth as auth_mod

    monkeypatch.setattr(auth_mod, "auth_disabled", lambda: False)
    monkeypatch.setattr(auth_mod, "allow_remote", lambda: False)
    app = FastAPI()
    app.include_router(connector_router.router)
    auth_mod.install_auth(
        app,
        token_provider=lambda: "test-token",
        public_paths={"/api/connectors/oauth/callback"},
    )
    client = TestClient(app)
    assert client.get("/api/connectors").status_code == 401
    callback = client.get(
        "/api/connectors/oauth/callback?state=" + "x" * 32 + "&code=bad"
    )
    assert callback.status_code == 400
    assert "Connection failed" in callback.text
    assert callback.headers["cache-control"] == "no-store"


def test_oauth_api_start_and_callback(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient

    import palimind.api_server as server
    from palimind.agents import oauth_connectors as oauth_module

    manager, _ = _manager(clock=lambda: 1000.0)
    monkeypatch.setattr(oauth_module, "manager", manager)
    with TestClient(server.app) as client:
        providers = client.get("/api/connectors/oauth/providers")
        assert providers.status_code == 200
        assert any(item["id"] == "google" for item in providers.json()["providers"])

        started = client.post(
            "/api/connectors/oauth/google/start",
            json={"redirect_uri": "http://127.0.0.1:8000/api/connectors/oauth/callback"},
        )
        assert started.status_code == 200
        state = started.json()["state"]

        callback = client.get(
            f"/api/connectors/oauth/callback?state={state}&code=auth-code"
        )
        assert callback.status_code == 200
        assert "Connected" in callback.text
        assert "access-token" not in callback.text
