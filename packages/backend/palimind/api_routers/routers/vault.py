"""Local credential vault API.

The API accepts a password on create/update but never returns one.  Agents use
``vault_list`` and ``browser_fill_login``; they cannot read the secret.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict

from palimind.security import vault

router = APIRouter(prefix="/api/vault", tags=["vault"])


class VaultItemIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    kind: str = "login"
    label: str = ""
    site: str = ""
    username: str = ""
    password: str = ""
    name: str = ""
    email: str = ""
    phone: str = ""
    address: str = ""
    text: str = ""
    name_on_card: str = ""
    number: str = ""
    expiry_month: str = ""
    expiry_year: str = ""
    security_code: str = ""


class VaultUpdateIn(BaseModel):
    model_config = ConfigDict(extra="allow")
    label: str | None = None
    site: str | None = None
    username: str | None = None
    password: str | None = None
    name: str | None = None
    email: str | None = None
    phone: str | None = None
    address: str | None = None
    text: str | None = None
    name_on_card: str | None = None
    number: str | None = None
    expiry_month: str | None = None
    expiry_year: str | None = None
    security_code: str | None = None


def _dump(model: BaseModel) -> dict[str, Any]:
    return {key: value for key, value in model.model_dump().items() if value is not None}


@router.get("/status")
def vault_status() -> dict[str, Any]:
    return vault.status()


@router.get("/items")
def list_items(kind: str = "") -> dict[str, Any]:
    try:
        return {"items": vault.list_items(kind)}
    except vault.VaultError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/items", status_code=201)
def create_item(payload: VaultItemIn) -> dict[str, Any]:
    try:
        return {"item": vault.create_item(payload.kind, _dump(payload), created_by="user")}
    except vault.VaultError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/items/{item_id}")
def update_item(item_id: str, payload: VaultUpdateIn) -> dict[str, Any]:
    try:
        return {"item": vault.update_item(item_id, _dump(payload))}
    except vault.VaultError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/items/{item_id}")
def delete_item(item_id: str) -> dict[str, Any]:
    return {"deleted": vault.delete_item(item_id), "item_id": item_id}
