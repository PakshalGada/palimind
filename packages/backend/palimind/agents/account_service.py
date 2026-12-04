"""Bundled local account service for remote invites and sessions.

This is intentionally not a hosted identity provider.  It gives a local or
self-hosted PaliMind host one-time email invites, member ids and bearer session
tokens, while storing only SHA-256 hashes at rest.  Chat, files and workspace
paths never enter this store.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROLES = ("view", "chat", "manage")


class AccountServiceError(RuntimeError):
    def __init__(self, message: str, *, status: int = 400):
        super().__init__(message)
        self.status = int(status)


def _home() -> Path:
    return Path(os.environ.get("PALIMIND_HOME", str(Path.home() / ".palimind"))).expanduser()


def _hash(value: str) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


class LocalAccountStore:
    def __init__(self, path: Path | None = None, *, clock: Callable[[], float] | None = None) -> None:
        self.path = path or (_home() / "accounts.json")
        self.clock = clock or time.time
        self._lock = threading.RLock()

    def _load(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"invites": [], "sessions": []}
        try:
            data = json.loads(self.path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            raise AccountServiceError("accounts.json is unreadable", status=500) from None
        if not isinstance(data, dict):
            raise AccountServiceError("accounts.json is malformed", status=500)
        data.setdefault("invites", [])
        data.setdefault("sessions", [])
        return data

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, separators=(",", ":")), "utf-8"
        )
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def create_invite(self, email: str, role: str = "view", *, ttl_s: int = 7 * 86400) -> dict[str, Any]:
        address = str(email or "").strip()
        if "@" not in address:
            raise AccountServiceError("a valid email is required")
        role = str(role or "view").lower()
        if role not in ROLES:
            raise AccountServiceError("role must be view, chat or manage")
        code = secrets.token_urlsafe(24)
        invite = {
            "id": f"inv_{uuid.uuid4().hex[:16]}",
            "email": address[:200],
            "role": role,
            "code_hash": _hash(code),
            "created_at": self.clock(),
            "expires_at": self.clock() + max(60, int(ttl_s or 86400)),
            "used_at": None,
        }
        with self._lock:
            data = self._load()
            data["invites"].append(invite)
            self._save(data)
        return {
            "invite_id": invite["id"],
            "email": invite["email"],
            "role": role,
            "code": code,
            "expires_at": invite["expires_at"],
        }

    def _find_by_hash(self, items: list[dict[str, Any]], value: str) -> dict[str, Any] | None:
        digest = _hash(value)
        for item in items:
            if item.get("code_hash") == digest or item.get("token_hash") == digest:
                return item
        return None

    def redeem(self, code: str, *, member: str = "") -> dict[str, Any]:
        value = str(code or "").strip()
        if not value:
            raise AccountServiceError("an invite code is required")
        with self._lock:
            data = self._load()
            invite = self._find_by_hash(data["invites"], value)
            if invite is None:
                raise AccountServiceError("invite not found", status=404)
            if invite.get("used_at"):
                raise AccountServiceError("invite has already been used", status=409)
            if float(invite.get("expires_at") or 0) < self.clock():
                raise AccountServiceError("invite has expired", status=410)
            member_id = str(member or f"member_{uuid.uuid4().hex[:12]}")
            token = secrets.token_urlsafe(32)
            session = {
                "id": f"ses_{uuid.uuid4().hex[:16]}",
                "member_id": member_id,
                "email": invite.get("email"),
                "role": invite.get("role") or "view",
                "token_hash": _hash(token),
                "created_at": self.clock(),
                "expires_at": self.clock() + 30 * 86400,
                "revoked_at": None,
            }
            invite["used_at"] = self.clock()
            data["sessions"].append(session)
            self._save(data)
        return {
            "session_id": session["id"],
            "member_id": member_id,
            "role": session["role"],
            "token": token,
            "expires_at": session["expires_at"],
        }

    def validate(self, token: str) -> dict[str, Any]:
        value = str(token or "").strip()
        if not value:
            raise AccountServiceError("an account token is required")
        with self._lock:
            data = self._load()
            session = self._find_by_hash(data["sessions"], value)
        if session is None or session.get("revoked_at"):
            raise AccountServiceError("session is invalid", status=401)
        if float(session.get("expires_at") or 0) < self.clock():
            raise AccountServiceError("session has expired", status=401)
        return {
            "valid": True,
            "session_id": session.get("id"),
            "member_id": session.get("member_id"),
            "role": session.get("role"),
            "expires_at": session.get("expires_at"),
        }

    def revoke(self, token: str) -> dict[str, Any]:
        value = str(token or "").strip()
        with self._lock:
            data = self._load()
            session = self._find_by_hash(data["sessions"], value)
            if session is None:
                raise AccountServiceError("session not found", status=404)
            session["revoked_at"] = self.clock()
            self._save(data)
        return {"revoked": True, "session_id": session.get("id")}

    def list_invites(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._load().get("invites") or []
        return [
            {
                "id": item.get("id"),
                "email": item.get("email"),
                "role": item.get("role"),
                "created_at": item.get("created_at"),
                "expires_at": item.get("expires_at"),
                "used": bool(item.get("used_at")),
            }
            for item in rows
        ]

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._load().get("sessions") or []
        return [
            {
                "id": item.get("id"),
                "member_id": item.get("member_id"),
                "email": item.get("email"),
                "role": item.get("role"),
                "created_at": item.get("created_at"),
                "expires_at": item.get("expires_at"),
                "revoked": bool(item.get("revoked_at")),
            }
            for item in rows
        ]


def local_store() -> LocalAccountStore:
    return LocalAccountStore()


__all__ = ["AccountServiceError", "LocalAccountStore", "ROLES", "local_store"]
