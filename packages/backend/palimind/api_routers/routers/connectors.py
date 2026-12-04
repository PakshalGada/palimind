"""Connector status and GitHub device-flow routes.

The routes expose metadata, never stored secrets.  GitHub device polling marks
the connector connected; callers can then use the helper routes/tools without
ever receiving the token.
"""

from __future__ import annotations

import html
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from palimind.agents import connectors, oauth_connectors

router = APIRouter(prefix="/api/connectors", tags=["connectors"])


def _raise(exc: Exception) -> None:
    detail = connectors.redact(str(exc))
    if isinstance(exc, connectors.ConnectorError):
        raise HTTPException(status_code=exc.status, detail=detail) from exc
    raise HTTPException(status_code=400, detail=detail) from exc


class DeviceStartIn(BaseModel):
    scope: str = "repo"


class DevicePollIn(BaseModel):
    device_code: str


class InstallationTokenIn(BaseModel):
    installation_id: int
    jwt: str


class OAuthStartIn(BaseModel):
    scopes: str = ""
    redirect_uri: str = ""


def _callback_html(title: str, detail: str, *, status: int = 200) -> HTMLResponse:
    body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:32rem;margin:12vh auto;padding:0 1rem;color:#1f2328}}
a{{color:inherit}}code{{background:#f0f0f0;padding:.1rem .3rem;border-radius:.25rem}}</style>
</head><body><h1>{html.escape(title)}</h1><p>{html.escape(detail)}</p>
<p><a href="/ui">Return to PaliMind</a></p></body></html>"""
    return HTMLResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


@router.get("")
def connectors_status() -> dict[str, Any]:
    return {
        "capabilities": connectors.registry.capabilities(),
        "connectors": connectors.registry.status(),
        "oauth": oauth_connectors.manager.status(),
    }


@router.get("/oauth/providers")
def oauth_providers() -> dict[str, Any]:
    return {
        "providers": oauth_connectors.manager.capabilities(),
        "status": oauth_connectors.manager.status(),
        "redirect_uri": oauth_connectors.DEFAULT_REDIRECT_URI,
    }


@router.post("/oauth/{provider_id}/start")
def oauth_start(provider_id: str, payload: OAuthStartIn, request: Request) -> dict[str, Any]:
    redirect = payload.redirect_uri or (
        str(request.base_url).rstrip("/") + oauth_connectors.CALLBACK_PATH
    )
    try:
        return oauth_connectors.manager.start(
            provider_id, scopes=payload.scopes, redirect_uri=redirect
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/oauth/callback")
def oauth_callback(
    state: str = "",
    code: str = "",
    error: str = "",
    error_description: str = "",
) -> HTMLResponse:
    if error:
        message = connectors.redact(error_description or error)
        return _callback_html("Connection failed", message, status=400)
    try:
        result = oauth_connectors.manager.finish(code, state)
    except Exception as exc:  # noqa: BLE001
        return _callback_html("Connection failed", connectors.redact(str(exc)), status=400)
    return _callback_html(
        f"Connected to {result.get('provider') or 'provider'}",
        "PaliMind stored the token. You can close this window.",
    )


@router.post("/oauth/{provider_id}/refresh")
def oauth_refresh(provider_id: str) -> dict[str, Any]:
    try:
        return oauth_connectors.manager.refresh(provider_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.delete("/oauth/{provider_id}")
def oauth_disconnect(provider_id: str) -> dict[str, Any]:
    try:
        return {"disconnected": oauth_connectors.manager.disconnect(provider_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/github/search")
def github_search(q: str, limit: int = 5) -> dict[str, Any]:
    try:
        return {"repositories": connectors.registry.github.search_repositories(q, limit)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/github/device/start")
def github_device_start(payload: DeviceStartIn) -> dict[str, Any]:
    try:
        return connectors.registry.github.device_start(payload.scope)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/github/device/poll")
def github_device_poll(payload: DevicePollIn) -> dict[str, Any]:
    try:
        return connectors.registry.github.device_poll(payload.device_code)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/github/installation-token")
def github_installation_token(payload: InstallationTokenIn) -> dict[str, Any]:
    try:
        return connectors.registry.github.installation_token(
            payload.installation_id, payload.jwt
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/onepassword/logins")
def onepassword_logins(site: str = "") -> dict[str, Any]:
    try:
        return {"logins": connectors.registry.onepassword.list_logins(site)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/bitwarden/logins")
def bitwarden_logins(site: str = "") -> dict[str, Any]:
    try:
        return {"logins": connectors.registry.bitwarden.list_logins(site)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}
