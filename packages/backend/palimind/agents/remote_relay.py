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


MAX_SDP_BYTES = 64 * 1024
MAX_ICE = 128
MAX_FRAMES = 300
MAX_FRAME_BYTES = 2 * 1024 * 1024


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
    offer: dict[str, Any] | None = None
    answer: dict[str, Any] | None = None
    ice: list[dict[str, Any]] = None  # type: ignore[assignment]
    frames: list[dict[str, Any]] = None  # type: ignore[assignment]
    frame_seq: int = 0
    video_codec: str = ""
    video_encoder: Any | None = None
    video_packets: list[dict[str, Any]] = None  # type: ignore[assignment]
    video_seq: int = 0
    peer: Any | None = None
    sfu: Any | None = None

    def __post_init__(self) -> None:
        if self.ice is None:
            self.ice = []
        if self.frames is None:
            self.frames = []
        if self.video_packets is None:
            self.video_packets = []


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
        self.peers: dict[str, set[Any]] = {}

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
        base = f"/api/remote/v1/relay/session/{session.id}"
        return {
            "session_id": session.id,
            "token": session.token,
            "expires_at": session.expires_at,
            "signature": session.metadata["signature"],
            "media": {
                "engine": "bundled",
                "video_url": f"{base}/media.mjpeg",
                "audio_url": f"{base}/media.wav",
                "frame_url": f"{base}/media/frame",
                "status_url": f"{base}/media/status",
                "video_format": "image/jpeg",
                "audio_format": "audio/wav",
            },
            **payload,
        }

    def get(self, session_id: str) -> RelaySession | None:
        session = self.sessions.get(str(session_id))
        if session is None:
            return None
        if session.expires_at < time.time():
            return None
        return session

    def add_peer(self, session_id: str, peer: Any) -> None:
        self.peers.setdefault(str(session_id), set()).add(peer)

    def remove_peer(self, session_id: str, peer: Any) -> None:
        peers = self.peers.get(str(session_id))
        if peers is not None:
            peers.discard(peer)
            if not peers:
                self.peers.pop(str(session_id), None)

    def peers_for(self, session_id: str) -> list[Any]:
        return list(self.peers.get(str(session_id)) or ())

    def close(self, session_id: str) -> bool:
        self.peers.pop(str(session_id), None)
        try:
            from palimind.agents.media_engine import engine as media_engine

            media_engine.close(session_id)
        except Exception:  # noqa: BLE001 - closing media is best effort
            pass
        session = self.sessions.pop(str(session_id), None)
        if session is not None and session.video_encoder is not None:
            try:
                session.video_encoder.close()
            except Exception:  # noqa: BLE001
                pass
        if session is not None and session.peer is not None:
            try:
                session.peer.close()
            except Exception:  # noqa: BLE001
                pass
        if session is not None and session.sfu is not None:
            try:
                session.sfu.close()
            except Exception:  # noqa: BLE001
                pass
        return session is not None

    def _live(self, session_id: str) -> RelaySession:
        session = self.get(session_id)
        if session is None:
            raise RelayError("Relay session not found or expired")
        return session

    def set_offer(self, session_id: str, sdp: dict[str, Any]) -> dict[str, Any]:
        session = self._live(session_id)
        text = str(sdp.get("sdp") or "")
        if len(text.encode("utf-8")) > MAX_SDP_BYTES:
            raise RelayError("offer is too large")
        session.offer = {"type": "offer", "sdp": text}
        session.offer_at = time.time()  # type: ignore[attr-defined]
        try:
            from palimind.agents.remote_media import codec_from_sdp

            codec = codec_from_sdp(text)
            if codec:
                session.video_codec = codec
        except Exception:  # noqa: BLE001 - SDP is opaque otherwise
            pass
        return {"session_id": session.id, "offer": session.offer}

    def set_answer(self, session_id: str, sdp: dict[str, Any]) -> dict[str, Any]:
        session = self._live(session_id)
        text = str(sdp.get("sdp") or "")
        if len(text.encode("utf-8")) > MAX_SDP_BYTES:
            raise RelayError("answer is too large")
        session.answer = {"type": "answer", "sdp": text}
        session.answer_at = time.time()  # type: ignore[attr-defined]
        return {"session_id": session.id, "answer": session.answer}

    def add_ice(self, session_id: str, candidate: dict[str, Any]) -> dict[str, Any]:
        session = self._live(session_id)
        if len(session.ice) >= MAX_ICE:
            raise RelayError(f"at most {MAX_ICE} ICE candidates are stored")
        entry = {
            "candidate": str(candidate.get("candidate") or "")[:2000],
            "sdpMid": candidate.get("sdpMid"),
            "sdpMLineIndex": candidate.get("sdpMLineIndex"),
            "from": str(candidate.get("from") or ""),
            "ts": time.time(),
        }
        session.ice.append(entry)
        return {"index": len(session.ice) - 1, **entry}

    def ice_since(self, session_id: str, since: int = 0) -> list[dict[str, Any]]:
        session = self._live(session_id)
        return session.ice[max(0, int(since or 0)) :]

    def start_video(
        self,
        session_id: str,
        *,
        codec: str = "",
        width: int = 1280,
        height: int = 720,
        fps: int = 15,
        bitrate: int = 1_500_000,
        encoder: Any | None = None,
    ) -> dict[str, Any]:
        session = self._live(session_id)
        selected = str(codec or session.video_codec or "vp8").lower()
        if selected not in ("vp8", "h264"):
            raise RelayError("video codec must be vp8 or h264")
        if session.video_encoder is not None:
            try:
                session.video_encoder.close()
            except Exception:  # noqa: BLE001
                pass
        if encoder is None:
            from palimind.agents.remote_media import make_encoder

            encoder = make_encoder(
                selected, width=width, height=height, fps=fps, bitrate=bitrate
            )
        session.video_codec = selected
        session.video_encoder = encoder
        session.video_packets = []
        session.video_seq = 0
        return {
            "session_id": session.id,
            "codec": selected,
            "width": int(getattr(encoder, "width", width)),
            "height": int(getattr(encoder, "height", height)),
            "fps": int(getattr(encoder, "fps", fps)),
        }

    def encode_video(self, session_id: str, image: bytes) -> list[dict[str, Any]]:
        session = self._live(session_id)
        if session.video_encoder is None:
            raise RelayError("video track is not started")
        packets = session.video_encoder.encode(bytes(image or b""))
        out: list[dict[str, Any]] = []
        for packet in packets:
            session.video_seq += 1
            item = packet.to_dict()
            item["seq"] = session.video_seq
            session.video_packets.append(item)
            out.append(item)
        if len(session.video_packets) > MAX_FRAMES:
            session.video_packets = session.video_packets[-MAX_FRAMES:]
        return out

    def video_since(self, session_id: str, since: int = 0) -> list[dict[str, Any]]:
        session = self._live(session_id)
        return [
            item
            for item in session.video_packets
            if int(item.get("seq") or 0) > max(0, int(since or 0))
        ]

    async def start_peer(
        self,
        session_id: str,
        *,
        width: int = 1280,
        height: int = 720,
        fps: int = 15,
        peer: Any | None = None,
    ) -> dict[str, Any]:
        session = self._live(session_id)
        if peer is None:
            from palimind.agents.webrtc_peer import AioRTCPeer

            peer = AioRTCPeer(width=width, height=height, fps=fps)
        if session.peer is not None:
            try:
                session.peer.close()
            except Exception:  # noqa: BLE001
                pass
        session.peer = peer
        offer = await peer.start_offer()
        session.offer = {"type": "offer", "sdp": offer.get("sdp", "")}
        if offer.get("codec"):
            session.video_codec = str(offer["codec"])
        return {**offer, "session_id": session.id}

    async def set_peer_answer(self, session_id: str, sdp: str) -> dict[str, Any]:
        session = self._live(session_id)
        if session.peer is None:
            raise RelayError("peer connection is not started")
        await session.peer.set_answer(str(sdp or ""))
        session.answer = {"type": "answer", "sdp": str(sdp or "")}
        return {"session_id": session.id, "answer": session.answer}

    async def add_peer_ice(self, session_id: str, candidate: dict[str, Any]) -> dict[str, Any]:
        session = self._live(session_id)
        if session.peer is None:
            raise RelayError("peer connection is not started")
        await session.peer.add_ice(candidate)
        return {"session_id": session.id, "added": True}

    def push_peer_image(self, session_id: str, image: bytes) -> dict[str, Any]:
        session = self._live(session_id)
        if session.peer is None:
            raise RelayError("peer connection is not started")
        return session.peer.push_image(bytes(image or b""))

    def peer_status(self, session_id: str) -> dict[str, Any]:
        session = self._live(session_id)
        if session.peer is None:
            return {"session_id": session.id, "started": False}
        return {"session_id": session.id, "started": True, **session.peer.status()}

    def start_sfu(
        self,
        session_id: str,
        *,
        width: int = 1280,
        height: int = 720,
        fps: int = 15,
        max_viewers: int = 8,
    ) -> dict[str, Any]:
        session = self._live(session_id)
        from palimind.agents.media_sfu import MediaSFU

        if session.sfu is None:
            session.sfu = MediaSFU(
                max_viewers=max_viewers, width=width, height=height, fps=fps
            )
        return {"session_id": session.id, "sfu": session.sfu.status()}

    async def add_sfu_viewer(
        self, session_id: str, viewer_id: str, *, peer: Any | None = None
    ) -> dict[str, Any]:
        session = self._live(session_id)
        if session.sfu is None:
            raise RelayError("SFU is not started")
        offer = await session.sfu.add_viewer(viewer_id, peer=peer)
        return {"session_id": session.id, **offer}

    async def sfu_answer(self, session_id: str, viewer_id: str, sdp: str) -> dict[str, Any]:
        session = self._live(session_id)
        if session.sfu is None:
            raise RelayError("SFU is not started")
        return await session.sfu.set_answer(viewer_id, sdp)

    async def sfu_ice(
        self, session_id: str, viewer_id: str, candidate: dict[str, Any]
    ) -> dict[str, Any]:
        session = self._live(session_id)
        if session.sfu is None:
            raise RelayError("SFU is not started")
        return await session.sfu.add_ice(viewer_id, candidate)

    def publish_sfu(self, session_id: str, image: bytes) -> dict[str, Any]:
        session = self._live(session_id)
        if session.sfu is None:
            raise RelayError("SFU is not started")
        return session.sfu.publish(image)

    def sfu_status(self, session_id: str) -> dict[str, Any]:
        session = self._live(session_id)
        if session.sfu is None:
            return {"session_id": session.id, "started": False}
        return {"session_id": session.id, "started": True, **session.sfu.status()}

    def remove_sfu_viewer(self, session_id: str, viewer_id: str) -> dict[str, Any]:
        session = self._live(session_id)
        if session.sfu is None:
            raise RelayError("SFU is not started")
        return {"removed": session.sfu.remove_viewer(viewer_id), "viewer_id": viewer_id}

    def stop_sfu(self, session_id: str) -> dict[str, Any]:
        session = self._live(session_id)
        if session.sfu is not None:
            session.sfu.close()
            session.sfu = None
        return {"session_id": session.id, "stopped": True}

    def add_frame(self, session_id: str, data: bytes) -> dict[str, Any]:
        session = self._live(session_id)
        payload = bytes(data or b"")
        if not payload:
            raise RelayError("frame is empty")
        if len(payload) > MAX_FRAME_BYTES:
            raise RelayError("frame is too large")
        session.frame_seq += 1
        entry = {"seq": session.frame_seq, "ts": time.time(), "data": payload}
        session.frames.append(entry)
        if len(session.frames) > MAX_FRAMES:
            session.frames = session.frames[-MAX_FRAMES:]
        return {"seq": entry["seq"], "ts": entry["ts"], "bytes": len(payload)}

    def frames_since(self, session_id: str, since: int = 0) -> list[dict[str, Any]]:
        session = self._live(session_id)
        return [
            item
            for item in session.frames
            if int(item.get("seq") or 0) > max(0, int(since or 0))
        ]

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
            "media": {
                "bundled": True,
                "video": "mjpeg",
                "audio": "pcm_s16le/wav",
            },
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
    def __init__(
        self,
        transport: AccountTransport | None = None,
        local: Any | None = None,
    ) -> None:
        self._transport = transport
        self._local = local

    def mode(self) -> str:
        if self._local is not None or os.environ.get("PALIMIND_ACCOUNT_SERVICE", "").strip().lower() == "local":
            return "local"
        if self._transport is not None or os.environ.get("PALIMIND_ACCOUNT_SERVICE_URL", "").strip():
            return "http"
        return "off"

    def configured(self) -> bool:
        return self.mode() != "off"

    def _local_store(self) -> Any:
        if self._local is None:
            from palimind.agents.account_service import LocalAccountStore

            self._local = LocalAccountStore()
        return self._local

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
        if self.mode() == "local":
            from palimind.agents.account_service import AccountServiceError

            try:
                return self._local_store().create_invite(address, role)
            except AccountServiceError as exc:
                raise AccountError(str(exc), status=exc.status) from exc
        return self._client().post("invites", {"email": address, "role": role})

    def redeem(self, code: str, member: str = "") -> dict[str, Any]:
        if self.mode() != "local":
            raise AccountError("redeem is only available in local account mode", status=501)
        from palimind.agents.account_service import AccountServiceError

        try:
            return self._local_store().redeem(code, member=member)
        except AccountServiceError as exc:
            raise AccountError(str(exc), status=exc.status) from exc

    def revoke(self, token: str) -> dict[str, Any]:
        if self.mode() != "local":
            raise AccountError("revoke is only available in local account mode", status=501)
        from palimind.agents.account_service import AccountServiceError

        try:
            return self._local_store().revoke(token)
        except AccountServiceError as exc:
            raise AccountError(str(exc), status=exc.status) from exc

    def validate(self, token: str) -> dict[str, Any]:
        value = str(token or "").strip()
        if not value:
            raise AccountError("account token is required")
        if self.mode() == "local":
            from palimind.agents.account_service import AccountServiceError

            try:
                return self._local_store().validate(value)
            except AccountServiceError as exc:
                raise AccountError(str(exc), status=exc.status) from exc
        return self._client().post("sessions/validate", {"token": value})

    def listing(self) -> dict[str, Any]:
        if self.mode() != "local":
            return {"mode": self.mode(), "invites": [], "sessions": []}
        store = self._local_store()
        return {
            "mode": "local",
            "invites": store.list_invites(),
            "sessions": store.list_sessions(),
        }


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
