"""Remote relay and optional account-service boundary.

The relay owns the transport decision, not chat data:

* **http**: the existing authenticated HTTP/SSE host contract.
* **webrtc**: a configured relay URL, ICE servers and a short-lived session
  token.  The media engine is external; PaliMind never carries chat/files
  through an account service.

The account boundary is optional and disabled by default.  It can create an
invite or validate an account session, but it receives no prompts, messages,
files or workspace paths.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from dataclasses import dataclass
from typing import Any, Protocol

SESSION_TTL_S = 300


class RelayError(RuntimeError):
    pass


class AccountError(RuntimeError):
    def __init__(self, message: str, *, status: int = 400):
        super().__init__(message)
        self.status = int(status)


@dataclass
class RelaySession:
    id: str
    agent_id: str
    member: str
    role: str
    transport: str
    token: str
    created_at: float
    expires_at: float
    metadata: dict[str, Any]


def _secret() -> bytes:
    return (os.environ.get("PALIMIND_RELAY_SECRET") or "palimind-local-relay").encode()


def _sign(session_id: str, token: str) -> str:
    body = f"{session_id}:{token}".encode()
    return hmac.new(_secret(), body, hashlib.sha256).hexdigest()


def _ice_servers() -> list[dict[str, Any]]:
    servers: list[dict[str, Any]] = [{"urls": ["stun:stun.l.google.com:19302"]}]
    turn = os.environ.get("PALIMIND_WEBRTC_TURN_URL", "").strip()
    if turn:
        item: dict[str, Any] = {"urls": [turn]}
        user = os.environ.get("PALIMIND_WEBRTC_TURN_USER", "").strip()
        credential = os.environ.get("PALIMIND_WEBRTC_TURN_PASSWORD", "").strip()
        if user:
            item["username"] = user
        if credential:
            item["credential"] = credential
        servers.append(item)
    return servers


class RelayBackend(Protocol):
    kind: str

    def configured(self) -> bool: ...

    def create(self, *, agent_id: str, member: str, role: str) -> dict[str, Any]: ...


class HTTPRelayBackend:
    kind = "http"

    def configured(self) -> bool:
        return True

    def create(self, *, agent_id: str, member: str, role: str) -> dict[str, Any]:
        return {
            "transport": "http",
            "base": "/api/remote/v1",
            "events": "/api/remote/v1/events",
            "agent_id": agent_id,
            "member": member,
            "role": role,
        }


class WebRTCRelayBackend:
    kind = "webrtc"

    def configured(self) -> bool:
        return bool(os.environ.get("PALIMIND_WEBRTC_RELAY_URL", "").strip())

    def create(self, *, agent_id: str, member: str, role: str) -> dict[str, Any]:
        url = os.environ.get("PALIMIND_WEBRTC_RELAY_URL", "").strip().rstrip("/")
        if not url:
            raise RelayError("WebRTC relay is not configured")
        return {
            "transport": "webrtc",
            "signaling_url": url,
            "ice_servers": _ice_servers(),
            "agent_id": agent_id,
            "member": member,
            "role": role,
        }


class FakeRelayBackend:
    """Deterministic relay for tests."""

    kind = "fake"

    def __init__(self, *, kind: str = "webrtc", fail: bool = False) -> None:
        self.kind = kind
        self.fail = fail
        self.created: list[dict[str, Any]] = []

    def configured(self) -> bool:
        return not self.fail

    def create(self, *, agent_id: str, member: str, role: str) -> dict[str, Any]:
        if self.fail:
            raise RelayError(f"{self.kind} relay is not configured")
        payload = {
            "transport": self.kind,
            "agent_id": agent_id,
            "member": member,
            "role": role,
        }
        self.created.append(payload)
        return payload


class RelayGateway:
    def __init__(self) -> None:
        self.sessions: dict[str, RelaySession] = {}

    def _backend(self, preferred: str) -> RelayBackend:
        choice = str(preferred or os.environ.get("PALIMIND_REMOTE_RELAY", "auto")).lower()
        http = HTTPRelayBackend()
        webrtc = WebRTCRelayBackend()
        if choice == "http":
            return http
        if choice == "webrtc":
            return webrtc
        # auto: WebRTC when configured, otherwise HTTP.
        return webrtc if webrtc.configured() else http

    def create(
        self,
        *,
        agent_id: str,
        member: str,
        role: str,
        transport: str = "",
    ) -> dict[str, Any]:
        backend = self._backend(transport)
        if not backend.configured():
            raise RelayError(
                "WebRTC relay is not configured; use the HTTP transport or set "
                "PALIMIND_WEBRTC_RELAY_URL"
            )
        payload = backend.create(agent_id=agent_id, member=member, role=role)
        session_id = f"relay_{secrets.token_hex(8)}"
        token = secrets.token_urlsafe(24)
        now = time.time()
        session = RelaySession(
            id=session_id,
            agent_id=str(agent_id),
            member=str(member or "owner"),
            role=str(role),
            transport=str(payload.get("transport") or backend.kind),
            token=token,
            created_at=now,
            expires_at=now + SESSION_TTL_S,
            metadata={**payload, "signature": _sign(session_id, token)},
        )
        self.sessions[session_id] = session
        return {
            "session_id": session.id,
            "token": session.token,
            "expires_at": session.expires_at,
            "signature": session.metadata["signature"],
            **payload,
        }

    def get(self, session_id: str) -> RelaySession | None:
        session = self.sessions.get(str(session_id))
        if session is None:
            return None
        if session.expires_at < time.time():
            return None
        return session

    def close(self, session_id: str) -> bool:
        return self.sessions.pop(str(session_id), None) is not None

    def status(self) -> dict[str, Any]:
        http = HTTPRelayBackend()
        webrtc = WebRTCRelayBackend()
        return {
            "mode": os.environ.get("PALIMIND_REMOTE_RELAY", "auto"),
            "transports": {
                "http": http.configured(),
                "webrtc": webrtc.configured(),
            },
            "active_sessions": sum(
                1 for session in self.sessions.values() if session.expires_at >= time.time()
            ),
        }


class AccountTransport(Protocol):
    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]: ...


class HTTPAccountTransport:
    def __init__(self, base_url: str, token: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        import httpx

        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        response = httpx.post(
            f"{self.base_url}/{path.lstrip('/')}",
            json=payload,
            headers=headers,
            timeout=10.0,
        )
        if response.status_code >= 400:
            raise AccountError(
                response.text[:500] or f"account service returned {response.status_code}",
                status=response.status_code,
            )
        data = response.json()
        return data if isinstance(data, dict) else {}


class FakeAccountTransport:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((path, dict(payload)))
        if path == "invites":
            return {"invite_id": "inv_1", "email": payload.get("email"), "role": payload.get("role")}
        if path == "sessions/validate":
            return {"valid": payload.get("token") == "good", "member": "bob"}
        raise AccountError("unknown account route", status=404)


class AccountBoundary:
    def __init__(self, transport: AccountTransport | None = None) -> None:
        self._transport = transport

    def configured(self) -> bool:
        return bool(os.environ.get("PALIMIND_ACCOUNT_SERVICE_URL", "").strip()) or self._transport is not None

    def _client(self) -> AccountTransport:
        if self._transport is not None:
            return self._transport
        url = os.environ.get("PALIMIND_ACCOUNT_SERVICE_URL", "").strip()
        if not url:
            raise AccountError("account service is not configured", status=503)
        return HTTPAccountTransport(url, os.environ.get("PALIMIND_ACCOUNT_SERVICE_TOKEN", "").strip())

    def invite(self, email: str, role: str = "view") -> dict[str, Any]:
        address = str(email or "").strip()
        if "@" not in address:
            raise AccountError("a valid email is required")
        if role not in ("view", "chat", "manage"):
            raise AccountError("role must be view, chat or manage")
        return self._client().post("invites", {"email": address, "role": role})

    def validate(self, token: str) -> dict[str, Any]:
        value = str(token or "").strip()
        if not value:
            raise AccountError("account token is required")
        return self._client().post("sessions/validate", {"token": value})


relay = RelayGateway()
accounts = AccountBoundary()


__all__ = [
    "AccountBoundary",
    "AccountError",
    "AccountTransport",
    "FakeAccountTransport",
    "FakeRelayBackend",
    "HTTPAccountTransport",
    "HTTPRelayBackend",
    "RelayError",
    "RelayGateway",
    "RelaySession",
    "WebRTCRelayBackend",
    "accounts",
    "relay",
]
