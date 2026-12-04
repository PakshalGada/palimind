"""Bundled OAuth 2.0 authorization-code + PKCE connectors.

PaliMind ships the flow, not a client secret.  The desktop/browser uses a
public client: the caller supplies a client id (public by design), the manager
creates a PKCE verifier and a one-time ``state``, and the local callback
exchanges the code without a client secret.  Tokens are written with ``0600``
permissions and are never returned to an agent or the API.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from palimind.agents.connectors import (
    ConnectorError,
    HTTPTransport,
    HttpxTransport,
    _connector_dir,
    redact,
)

CALLBACK_PATH = "/api/connectors/oauth/callback"
DEFAULT_REDIRECT_URI = f"http://127.0.0.1:8000{CALLBACK_PATH}"
PENDING_TTL = 600.0
_STATE_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")


@dataclass(frozen=True)
class OAuthProvider:
    id: str
    label: str
    authorize_url: str
    token_url: str
    client_id_env: str
    scopes: str
    extra_auth: tuple[tuple[str, str], ...] = ()


def _providers(env: dict[str, str]) -> dict[str, OAuthProvider]:
    providers = {
        "google": OAuthProvider(
            "google",
            "Google",
            "https://accounts.google.com/o/oauth2/v2/auth",
            "https://oauth2.googleapis.com/token",
            "PALIMIND_GOOGLE_CLIENT_ID",
            "openid email profile",
            (("access_type", "offline"), ("prompt", "consent")),
        ),
        "microsoft": OAuthProvider(
            "microsoft",
            "Microsoft",
            "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
            "https://login.microsoftonline.com/common/oauth2/v2.0/token",
            "PALIMIND_MICROSOFT_CLIENT_ID",
            "openid email profile offline_access",
        ),
    }
    authorize = str(env.get("PALIMIND_OAUTH_AUTHORIZE_URL") or "").strip()
    token = str(env.get("PALIMIND_OAUTH_TOKEN_URL") or "").strip()
    client = str(env.get("PALIMIND_OAUTH_CLIENT_ID") or "").strip()
    if authorize and token and client:
        providers["oidc"] = OAuthProvider(
            "oidc",
            "OIDC",
            authorize,
            token,
            "PALIMIND_OAUTH_CLIENT_ID",
            str(env.get("PALIMIND_OAUTH_SCOPES") or "openid email profile").strip(),
        )
    return providers


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _write_private(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
    tmp.write_text(json.dumps(data, separators=(",", ":")), "utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _read_private(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


class OAuthManager:
    def __init__(
        self,
        *,
        transport: HTTPTransport | None = None,
        env: dict[str, str] | None = None,
        clock: Any | None = None,
    ) -> None:
        self.transport = transport or HttpxTransport()
        self._env = env
        self.clock = clock or time.time

    def _environment(self) -> dict[str, str]:
        return dict(os.environ) if self._env is None else dict(self._env)

    def _providers(self) -> dict[str, OAuthProvider]:
        return _providers(self._environment())

    def _provider(self, provider_id: str) -> OAuthProvider:
        provider = self._providers().get(str(provider_id or "").strip())
        if provider is None:
            raise ConnectorError(f"unknown OAuth provider: {provider_id}", status=404)
        return provider

    def _token_path(self, provider: OAuthProvider) -> Path:
        return _connector_dir() / f"oauth-{provider.id}.json"

    def _pending_path(self, state: str) -> Path:
        value = str(state or "").strip()
        if not _STATE_RE.match(value):
            raise ConnectorError("invalid OAuth state", status=400)
        return _connector_dir() / "oauth_pending" / f"{value}.json"

    def _client_id(self, provider: OAuthProvider) -> str:
        return str(self._environment().get(provider.client_id_env) or "").strip()

    def capabilities(self, provider_id: str = "") -> list[dict[str, Any]]:
        providers = self._providers()
        if provider_id:
            providers = {provider_id: self._provider(provider_id)}
        return [
            {
                "id": provider.id,
                "label": provider.label,
                "authorization_code": True,
                "pkce": True,
                "client_secret_required": False,
                "client_id_configured": bool(self._client_id(provider)),
                "scopes": provider.scopes,
                "callback_path": CALLBACK_PATH,
            }
            for provider in providers.values()
        ]

    def status(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for item in self.capabilities():
            provider = self._providers()[item["id"]]
            stored = _read_private(self._token_path(provider))
            token = str(stored.get("access_token") or "")
            expires_at = float(stored.get("expires_at") or 0)
            out.append(
                {
                    **item,
                    "connected": bool(token),
                    "expired": bool(token and expires_at and expires_at <= float(self.clock())),
                    "expires_at": expires_at or None,
                    "scope": str(stored.get("scope") or ""),
                    "token_hint": f"…{token[-4:]}" if token else "",
                    "redirect_uri": DEFAULT_REDIRECT_URI,
                }
            )
        return out

    def start(
        self,
        provider_id: str,
        *,
        scopes: str = "",
        redirect_uri: str = "",
    ) -> dict[str, Any]:
        provider = self._provider(provider_id)
        client_id = self._client_id(provider)
        if not client_id:
            raise ConnectorError(
                f"{provider.client_id_env} is not configured", status=503
            )
        scope = str(scopes or provider.scopes).strip()
        redirect = str(redirect_uri or DEFAULT_REDIRECT_URI).strip()
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
        now = float(self.clock())
        _write_private(
            self._pending_path(state),
            {
                "provider": provider.id,
                "client_id": client_id,
                "verifier": verifier,
                "redirect_uri": redirect,
                "scopes": scope,
                "created_at": now,
            },
        )
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect,
            "scope": scope,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            **dict(provider.extra_auth),
        }
        return {
            "provider": provider.id,
            "authorization_url": f"{provider.authorize_url}?{urlencode(params)}",
            "state": state,
            "redirect_uri": redirect,
            "scopes": scope,
            "expires_at": now + PENDING_TTL,
        }

    def finish(self, code: str, state: str) -> dict[str, Any]:
        state = str(state or "").strip()
        if not state or not str(code or "").strip():
            raise ConnectorError("OAuth callback is missing code or state", status=400)
        path = self._pending_path(state)
        pending = _read_private(path)
        if not pending:
            raise ConnectorError("OAuth state is unknown or already used", status=400)
        try:
            path.unlink()
        except OSError:
            pass
        created = float(pending.get("created_at") or 0)
        if not created or float(self.clock()) - created > PENDING_TTL:
            raise ConnectorError("OAuth state expired", status=400)
        provider = self._provider(str(pending.get("provider") or ""))
        client_id = str(pending.get("client_id") or self._client_id(provider))
        redirect = str(pending.get("redirect_uri") or DEFAULT_REDIRECT_URI)
        payload = {
            "grant_type": "authorization_code",
            "code": str(code).strip(),
            "client_id": client_id,
            "redirect_uri": redirect,
            "code_verifier": str(pending.get("verifier") or ""),
        }
        data = self.transport.post_form(provider.token_url, payload)
        return self._save_tokens(provider, data, client_id=client_id)

    def _save_tokens(
        self, provider: OAuthProvider, data: dict[str, Any], *, client_id: str
    ) -> dict[str, Any]:
        if data.get("error"):
            raise ConnectorError(
                redact(data.get("error_description") or data.get("error")),
                status=400,
            )
        access = str(data.get("access_token") or "")
        if not access:
            raise ConnectorError("OAuth provider returned no access token", status=400)
        now = float(self.clock())
        expires_in = float(data.get("expires_in") or 0)
        stored = {
            "access_token": access,
            "refresh_token": str(data.get("refresh_token") or ""),
            "token_type": str(data.get("token_type") or "Bearer"),
            "scope": str(data.get("scope") or ""),
            "client_id": client_id,
            "obtained_at": now,
            "expires_at": now + expires_in if expires_in > 0 else 0,
        }
        _write_private(self._token_path(provider), stored)
        return {
            "provider": provider.id,
            "connected": True,
            "scope": stored["scope"],
            "expires_at": stored["expires_at"] or None,
            "token_hint": f"…{access[-4:]}",
        }

    def refresh(self, provider_id: str) -> dict[str, Any]:
        provider = self._provider(provider_id)
        stored = _read_private(self._token_path(provider))
        refresh_token = str(stored.get("refresh_token") or "")
        if not refresh_token:
            raise ConnectorError("this provider has no refresh token", status=400)
        client_id = str(stored.get("client_id") or self._client_id(provider))
        data = self.transport.post_form(
            provider.token_url,
            {
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
                "client_id": client_id,
            },
        )
        if not data.get("refresh_token"):
            data = {**data, "refresh_token": refresh_token}
        return self._save_tokens(provider, data, client_id=client_id)

    def disconnect(self, provider_id: str) -> bool:
        provider = self._provider(provider_id)
        try:
            self._token_path(provider).unlink()
            return True
        except FileNotFoundError:
            return False

    def pending_status(self, state: str) -> dict[str, Any]:
        pending = _read_private(self._pending_path(str(state or "").strip()))
        if not pending:
            return {"valid": False}
        created = float(pending.get("created_at") or 0)
        valid = bool(created) and float(self.clock()) - created <= PENDING_TTL
        return {
            "valid": valid,
            "provider": str(pending.get("provider") or ""),
            "expires_at": created + PENDING_TTL if created else None,
        }


manager = OAuthManager()


__all__ = [
    "CALLBACK_PATH",
    "DEFAULT_REDIRECT_URI",
    "OAuthManager",
    "OAuthProvider",
    "manager",
]
