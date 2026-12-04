"""Connector status and GitHub device-flow routes.

The routes expose metadata, never stored secrets.  GitHub device polling marks
the connector connected; callers can then use the helper routes/tools without
ever receiving the token.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from palimind.agents import connectors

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


@router.get("")
def connectors_status() -> dict[str, Any]:
    return {
        "capabilities": connectors.registry.capabilities(),
        "connectors": connectors.registry.status(),
    }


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
