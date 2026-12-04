"""Local encrypted credential vault.

The vault is intentionally small and local-first:

* one AES-GCM envelope in ``~/.palimind/vault.json``;
* a 32-byte key in ``~/.palimind/vault.key`` with mode ``0600``;
* logins, contacts and notes only (no payment cards);
* reads for agents never include a password.

This is not an OS keyring.  A key file next to the envelope gives the same
protection as a ``0600`` secrets file; the encryption prevents a copied JSON
file or a database backup from exposing the values.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

MAGIC = b"PMVAULT1"
_lock = threading.RLock()

LOGIN_FIELDS = ("label", "site", "username", "password")
CONTACT_FIELDS = ("label", "name", "email", "phone", "address")


class VaultError(RuntimeError):
    """Raised when the vault cannot be opened or a value is invalid."""


def _home() -> Path:
    return Path(os.environ.get("PALIMIND_HOME", str(Path.home() / ".palimind"))).expanduser()


def vault_dir() -> Path:
    path = _home()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _key_path() -> Path:
    return vault_dir() / "vault.key"


def _data_path() -> Path:
    return vault_dir() / "vault.json"


def _key() -> bytes:
    path = _key_path()
    if path.exists():
        raw = path.read_bytes()
        if len(raw) != 32:
            raise VaultError("vault.key is corrupted")
        return raw
    raw = os.urandom(32)
    path.write_bytes(raw)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return raw


def _empty() -> dict[str, Any]:
    return {"version": 1, "items": []}


def _load() -> dict[str, Any]:
    path = _data_path()
    if not path.exists():
        return _empty()
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise VaultError(f"could not read the vault: {exc}") from exc
    if not data.startswith(MAGIC):
        raise VaultError("vault.json is not a PaliMind vault")
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        nonce = data[len(MAGIC) : len(MAGIC) + 12]
        ciphertext = data[len(MAGIC) + 12 :]
        plain = AESGCM(_key()).decrypt(nonce, ciphertext, None)
        payload = json.loads(plain.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise VaultError("vault.json cannot be decrypted with the local key") from exc
    if not isinstance(payload, dict):
        raise VaultError("vault.json is malformed")
    payload.setdefault("version", 1)
    payload.setdefault("items", [])
    return payload


def _save(payload: dict[str, Any]) -> None:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    plain = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    nonce = os.urandom(12)
    ciphertext = AESGCM(_key()).encrypt(nonce, plain, None)
    path = _data_path()
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(MAGIC + nonce + ciphertext)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _public(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if key not in ("password",)}


def list_items(kind: str = "") -> list[dict[str, Any]]:
    with _lock:
        items = _load().get("items") or []
    wanted = str(kind or "").strip().lower()
    return [
        _public(item)
        for item in items
        if isinstance(item, dict) and (not wanted or item.get("kind") == wanted)
    ]


def get_item(item_id: str) -> dict[str, Any] | None:
    with _lock:
        for item in _load().get("items") or []:
            if isinstance(item, dict) and item.get("id") == str(item_id):
                return dict(item)
    return None


def get_login_for_fill(item_id: str = "", site: str = "") -> dict[str, Any] | None:
    """Internal lookup that may return a password. Never expose over a tool."""
    with _lock:
        items = _load().get("items") or []
    for item in items:
        if not isinstance(item, dict) or item.get("kind") != "login":
            continue
        if item_id and item.get("id") == str(item_id):
            return dict(item)
        if site and str(item.get("site") or "").rstrip("/") == str(site).rstrip("/"):
            return dict(item)
    return None


def _validate(kind: str, fields: dict[str, Any]) -> dict[str, Any]:
    kind = str(kind or "").strip().lower()
    if kind not in ("login", "contact", "note"):
        raise VaultError("kind must be login, contact or note")
    allowed = LOGIN_FIELDS if kind == "login" else CONTACT_FIELDS if kind == "contact" else ("label", "text")
    clean = {
        key: str(fields.get(key) or "").strip()
        for key in allowed
        if key in fields
    }
    if kind == "login":
        site = clean.get("site") or ""
        if not site.startswith("https://"):
            raise VaultError("a login site must start with https://")
        if not clean.get("password"):
            raise VaultError("a login needs a password")
    return clean


def create_item(kind: str, fields: dict[str, Any], *, created_by: str = "user") -> dict[str, Any]:
    clean = _validate(kind, fields)
    item = {
        "id": f"vault_{uuid.uuid4().hex}",
        "kind": str(kind).lower(),
        **clean,
        "created_by": str(created_by or "user"),
        "created_at": time.time(),
        "updated_at": time.time(),
    }
    with _lock:
        payload = _load()
        items = list(payload.get("items") or [])
        items.append(item)
        payload["items"] = items
        _save(payload)
    return _public(item)


def update_item(item_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        payload = _load()
        items = list(payload.get("items") or [])
        for index, item in enumerate(items):
            if not isinstance(item, dict) or item.get("id") != str(item_id):
                continue
            kind = str(item.get("kind") or "")
            clean = _validate(kind, {**item, **fields})
            updated = {**item, **clean, "updated_at": time.time()}
            items[index] = updated
            payload["items"] = items
            _save(payload)
            return _public(updated)
    raise VaultError("vault item not found")


def delete_item(item_id: str) -> bool:
    with _lock:
        payload = _load()
        items = payload.get("items") or []
        remaining = [item for item in items if not isinstance(item, dict) or item.get("id") != str(item_id)]
        if len(remaining) == len(items):
            return False
        payload["items"] = remaining
        _save(payload)
        return True


def status() -> dict[str, Any]:
    try:
        items = list_items()
        return {"available": True, "items": len(items), "path": str(_data_path())}
    except VaultError as exc:
        return {"available": False, "error": str(exc), "path": str(_data_path())}


__all__ = [
    "VaultError",
    "create_item",
    "delete_item",
    "get_item",
    "get_login_for_fill",
    "list_items",
    "status",
    "update_item",
]
