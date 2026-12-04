"""Versioned remote-host contract.

This is the local-first Team API: the same authenticated host, addressed by a
small stable contract instead of the full v2 UI surface.  Capabilities are
advertised up front so a phone, browser or another computer can negotiate what
it supports without guessing.
"""

from __future__ import annotations

import asyncio
import base64
import hmac
from typing import Any

from fastapi import (
    APIRouter,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from palimind.agent_os.domain.errors import AgentOSError
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat as chat_service
from palimind.agent_os.services import reviews as review_service
from palimind.agent_os.services import work as work_service
from palimind.agent_os.store import reviews as review_store
from palimind.agent_os.store import runs as run_store

VERSION = "1.0"
MIN_VERSION = "1.0"
CAPABILITIES = (
    "agents",
    "agent-status",
    "sessions",
    "messages",
    "events",
    "events-replay",
    "tasks",
    "approvals",
    "questions",
    "reviews",
    "usage",
    "roles",
    "remote-desktop",
    "relay-http",
    "relay-webrtc",
    "accounts",
    "connectors",
    "video-track",
    "webrtc-peer",
    "sfu",
    "browser-live-view",
    "browser-tab-control",
    "bundled-media",
)
ROLE_LEVELS = {"none": 0, "view": 1, "chat": 2, "manage": 3}


def _member(request: Request) -> str:
    header = request.headers.get("x-palimind-member", "").strip()
    if header:
        return header
    return str(request.query_params.get("member") or "").strip()


def _role_for(agent: Any, member: str) -> str:
    if not member:
        return "owner"
    role = str((agent.remote_roles or {}).get(member) or "none").lower()
    return role if role in ROLE_LEVELS else "none"


def _require(request: Request, agent_id: str, minimum: str) -> tuple[Any, str]:
    try:
        agent = agent_service.get_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    role = _role_for(agent, _member(request))
    if role == "owner":
        return agent, role
    if ROLE_LEVELS.get(role, 0) < ROLE_LEVELS[minimum]:
        raise HTTPException(
            status_code=403,
            detail=f"Role '{role}' cannot perform '{minimum}' on this agent",
        )
    return agent, role


def _require_owner(request: Request) -> None:
    if _member(request):
        raise HTTPException(status_code=403, detail="Only the host owner can change roles")


def _visible_agents(request: Request) -> list[dict[str, Any]]:
    member = _member(request)
    rows = agent_service.list_agents(include_archived=True)
    if not member:
        return rows
    return [
        row
        for row in rows
        if _role_for(agent_service.get_agent(str(row["id"])), member) != "none"
    ]
router = APIRouter(prefix="/api/remote/v1", tags=["remote"])


def _raise(exc: Exception) -> None:
    if isinstance(exc, AgentOSError):
        status = getattr(exc, "status_code", 400) or 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    raise HTTPException(status_code=400, detail=str(exc)) from exc


class SessionIn(BaseModel):
    title: str = ""
    kind: str = "chat"


class MessageIn(BaseModel):
    text: str
    attachments: list[dict[str, Any]] = Field(default_factory=list)


class ReviewDecisionIn(BaseModel):
    scope: str = "once"
    preference: str = ""
    decision: str = ""
    args: dict[str, Any] | None = None


class ReviewAnswerIn(BaseModel):
    answer: str


class RoleMapIn(BaseModel):
    roles: dict[str, str] = Field(default_factory=dict)


class RelaySessionIn(BaseModel):
    agent_id: str
    transport: str = ""


class AccountInviteIn(BaseModel):
    email: str
    role: str = "view"


class AccountTokenIn(BaseModel):
    token: str


class AccountRedeemIn(BaseModel):
    code: str
    member: str = ""


class SdpIn(BaseModel):
    sdp: str
    type: str = ""


class IceIn(BaseModel):
    candidate: str
    sdpMid: str | None = None
    sdpMLineIndex: int | None = None
    source: str = Field(default="", alias="from")


class VideoStartIn(BaseModel):
    codec: str = ""
    width: int = 1280
    height: int = 720
    fps: int = 15
    bitrate: int = 1_500_000
    max_viewers: int = 8


class ViewerIn(BaseModel):
    viewer_id: str


@router.get("/capabilities")
def capabilities(
    request: Request,
    capabilities: str = Query(default=""),
) -> dict[str, Any]:
    requested_version = request.headers.get("x-palimind-remote-version", "").strip()
    if requested_version:
        try:
            major = int(requested_version.split(".", 1)[0])
        except ValueError:
            major = 0
        if major != int(VERSION.split(".", 1)[0]):
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported remote version {requested_version}; host speaks {VERSION}",
            )
    wanted = [item.strip() for item in capabilities.split(",") if item.strip()]
    supported = [item for item in wanted if item in CAPABILITIES]
    unsupported = [item for item in wanted if item not in CAPABILITIES]
    return {
        "protocol": "palimind-remote",
        "version": VERSION,
        "min_version": MIN_VERSION,
        "capabilities": list(CAPABILITIES),
        "supported": supported,
        "unsupported": unsupported,
        "stream": "/api/remote/v1/events",
        "auth": "bearer",
        "role_levels": dict(ROLE_LEVELS),
        "member": _member(request) or "owner",
    }


@router.get("/agents")
def agents(request: Request, include_archived: bool = False) -> dict[str, Any]:
    member = _member(request)
    rows = _visible_agents(request)
    if not include_archived:
        rows = [row for row in rows if not row.get("archived_at")]
    return {
        "agents": rows,
        "member": member or "owner",
    }


@router.get("/agents/{agent_id}/status")
def agent_status(request: Request, agent_id: str) -> dict[str, Any]:
    agent, role = _require(request, agent_id, "view")
    runs = run_store.list_runs(agent_id, limit=5)
    latest = runs[0].to_dict() if runs else None
    active = next(
        (run.to_dict() for run in runs if run.status.value in ("running", "waiting")),
        None,
    )
    return {
        "agent_id": agent.id,
        "name": agent.name,
        "display_name": agent.display_name,
        "status": agent.status.value,
        "hidden": bool(agent.hidden_at),
        "archived_at": agent.archived_at,
        "role": role,
        "latest_run": latest,
        "active_run": active,
    }


@router.get("/agents/{agent_id}/sessions")
def sessions(request: Request, agent_id: str, limit: int = 50) -> dict[str, Any]:
    _require(request, agent_id, "view")
    try:
        rows = chat_service.list_threads(agent_id, limit=limit)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"sessions": [thread.to_dict() for thread in rows]}


@router.post("/agents/{agent_id}/sessions", status_code=201)
def create_session(request: Request, agent_id: str, payload: SessionIn) -> dict[str, Any]:
    _require(request, agent_id, "chat")
    try:
        thread = chat_service.create_thread(
            agent_id, title=payload.title, kind=payload.kind
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"session": thread.to_dict()}


@router.get("/sessions/{thread_id}/messages")
def messages(
    request: Request, thread_id: str, limit: int = 200, before: str = ""
) -> dict[str, Any]:
    thread = chat_service.get_thread(thread_id)
    _require(request, thread.agent_id, "view")
    try:
        rows = chat_service.messages(thread_id, limit=limit, before=before)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"messages": [message.to_dict() for message in rows]}


@router.post("/sessions/{thread_id}/messages", status_code=202)
async def post_message(
    request: Request,
    thread_id: str,
    payload: MessageIn,
    wait: bool = False,
) -> dict[str, Any]:
    thread = chat_service.get_thread(thread_id)
    _require(request, thread.agent_id, "chat")
    try:
        result = chat_service.send_message(
            thread.agent_id,
            payload.text,
            thread_id=thread_id,
            wait=True,
            attachments=payload.attachments,
        )
        task = result.get("task")
        if wait and isinstance(task, asyncio.Task):
            await task
            run = run_store.get_run(str(result["run"].id)) or result["run"]
            return {
                "thread": result["thread"].to_dict(),
                "message": result["message"].to_dict(),
                "run": run.to_dict(),
            }
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {
        "thread": result["thread"].to_dict(),
        "message": result["message"].to_dict(),
        "run": result["run"].to_dict(),
    }


@router.get("/relay/status")
def relay_status() -> dict[str, Any]:
    from palimind.agents import remote_relay

    return remote_relay.relay.status()


@router.post("/relay/session", status_code=201)
def create_relay_session(request: Request, payload: RelaySessionIn) -> dict[str, Any]:
    from palimind.agents import remote_relay

    agent, role = _require(request, payload.agent_id, "view")
    try:
        session = remote_relay.relay.create(
            agent_id=agent.id,
            member=_member(request) or "owner",
            role=role,
            transport=payload.transport,
        )
    except remote_relay.RelayError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"session": session}


@router.delete("/relay/session/{session_id}")
def close_relay_session(request: Request, session_id: str) -> dict[str, Any]:
    from palimind.agents import remote_relay

    session = remote_relay.relay.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Relay session not found")
    member = _member(request)
    if member and member != session.member:
        raise HTTPException(status_code=403, detail="This relay session belongs to another member")
    _require(request, session.agent_id, "view")
    return {"closed": remote_relay.relay.close(session_id), "session_id": session_id}


def _relay_session(request: Request, session_id: str) -> Any:
    from palimind.agents import remote_relay

    session = remote_relay.relay.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Relay session not found or expired")
    token = (
        request.headers.get("x-palimind-relay-token", "")
        or str(request.query_params.get("relay_token") or "")
    ).strip()
    if token and not hmac.compare_digest(token, session.token):
        raise HTTPException(status_code=403, detail="Invalid relay session token")
    member = _member(request)
    if member and member != session.member:
        raise HTTPException(status_code=403, detail="This relay session belongs to another member")
    _require(request, session.agent_id, "view")
    return session


@router.post("/relay/session/{session_id}/offer")
def relay_offer(request: Request, session_id: str, payload: SdpIn) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    try:
        return remote_relay.relay.set_offer(session_id, {"sdp": payload.sdp})
    except remote_relay.RelayError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/relay/session/{session_id}/offer")
def get_relay_offer(request: Request, session_id: str) -> dict[str, Any]:
    session = _relay_session(request, session_id)
    return {"offer": session.offer}


@router.post("/relay/session/{session_id}/answer")
def relay_answer(request: Request, session_id: str, payload: SdpIn) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    try:
        return remote_relay.relay.set_answer(session_id, {"sdp": payload.sdp})
    except remote_relay.RelayError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/relay/session/{session_id}/answer")
def get_relay_answer(request: Request, session_id: str) -> dict[str, Any]:
    session = _relay_session(request, session_id)
    return {"answer": session.answer}


@router.post("/relay/session/{session_id}/ice")
def relay_ice(request: Request, session_id: str, payload: IceIn) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    try:
        candidate = remote_relay.relay.add_ice(
            session_id,
            {
                "candidate": payload.candidate,
                "sdpMid": payload.sdpMid,
                "sdpMLineIndex": payload.sdpMLineIndex,
                "from": payload.source,
            },
        )
    except remote_relay.RelayError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"candidate": candidate}


@router.get("/relay/session/{session_id}/ice")
def relay_ice_list(
    request: Request, session_id: str, since: int = 0
) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    try:
        return {"candidates": remote_relay.relay.ice_since(session_id, since)}
    except remote_relay.RelayError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/relay/session/{session_id}/frame")
async def relay_frame(request: Request, session_id: str) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    body = await request.body()
    try:
        return {"frame": remote_relay.relay.add_frame(session_id, body)}
    except remote_relay.RelayError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/relay/session/{session_id}/frames")
def relay_frames(
    request: Request, session_id: str, since: int = 0
) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    try:
        frames = remote_relay.relay.frames_since(session_id, since)
    except remote_relay.RelayError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {
        "frames": [
            {
                "seq": item["seq"],
                "ts": item["ts"],
                "data": base64.b64encode(item["data"]).decode("ascii"),
            }
            for item in frames
        ]
    }


@router.post("/relay/session/{session_id}/video/start")
def relay_video_start(
    request: Request, session_id: str, payload: VideoStartIn
) -> dict[str, Any]:
    from palimind.agents import remote_relay

    session = _relay_session(request, session_id)
    _require(request, session.agent_id, "manage")
    try:
        return {
            "video": remote_relay.relay.start_video(
                session_id,
                codec=payload.codec,
                width=payload.width,
                height=payload.height,
                fps=payload.fps,
                bitrate=payload.bitrate,
            )
        }
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/relay/session/{session_id}/video/frame")
async def relay_video_frame(request: Request, session_id: str) -> dict[str, Any]:
    from palimind.agents import remote_relay

    session = _relay_session(request, session_id)
    _require(request, session.agent_id, "manage")
    image = await request.body()
    try:
        packets = remote_relay.relay.encode_video(session_id, image)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    for peer in remote_relay.relay.peers_for(session_id):
        try:
            await peer.send_json({"type": "video", "packets": packets})
        except Exception:  # noqa: BLE001
            continue
    return {"packets": packets}


@router.get("/relay/session/{session_id}/video/packets")
def relay_video_packets(
    request: Request, session_id: str, since: int = 0
) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    try:
        return {"packets": remote_relay.relay.video_since(session_id, since)}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/relay/session/{session_id}/sfu/start")
def sfu_start(
    request: Request, session_id: str, payload: VideoStartIn
) -> dict[str, Any]:
    from palimind.agents import remote_relay

    session = _relay_session(request, session_id)
    _require(request, session.agent_id, "manage")
    try:
        return {
            "sfu": remote_relay.relay.start_sfu(
                session_id,
                width=payload.width,
                height=payload.height,
                fps=payload.fps,
                max_viewers=payload.max_viewers,
            )
        }
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/relay/session/{session_id}/sfu/viewers", status_code=201)
async def sfu_add_viewer(
    request: Request, session_id: str, payload: ViewerIn
) -> dict[str, Any]:
    from palimind.agents import remote_relay

    session = _relay_session(request, session_id)
    _require(request, session.agent_id, "manage")
    try:
        return {
            "viewer": await remote_relay.relay.add_sfu_viewer(
                session_id, payload.viewer_id
            )
        }
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/relay/session/{session_id}/sfu/viewers/{viewer_id}/answer")
async def sfu_answer(
    request: Request, session_id: str, viewer_id: str, payload: SdpIn
) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    try:
        return await remote_relay.relay.sfu_answer(session_id, viewer_id, payload.sdp)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/relay/session/{session_id}/sfu/viewers/{viewer_id}/ice")
async def sfu_ice(
    request: Request, session_id: str, viewer_id: str, payload: IceIn
) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    try:
        return await remote_relay.relay.sfu_ice(
            session_id,
            viewer_id,
            {
                "candidate": payload.candidate,
                "sdpMid": payload.sdpMid,
                "sdpMLineIndex": payload.sdpMLineIndex,
            },
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/relay/session/{session_id}/sfu/frame")
async def sfu_frame(request: Request, session_id: str) -> dict[str, Any]:
    from palimind.agents import remote_relay

    session = _relay_session(request, session_id)
    _require(request, session.agent_id, "manage")
    image = await request.body()
    try:
        return {"publish": remote_relay.relay.publish_sfu(session_id, image)}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/relay/session/{session_id}/sfu/status")
def sfu_status(request: Request, session_id: str) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    try:
        return {"sfu": remote_relay.relay.sfu_status(session_id)}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/relay/session/{session_id}/sfu/viewers/{viewer_id}")
def sfu_remove_viewer(request: Request, session_id: str, viewer_id: str) -> dict[str, Any]:
    from palimind.agents import remote_relay

    session = _relay_session(request, session_id)
    _require(request, session.agent_id, "manage")
    return remote_relay.relay.remove_sfu_viewer(session_id, viewer_id)


@router.post("/relay/session/{session_id}/sfu/stop")
def sfu_stop(request: Request, session_id: str) -> dict[str, Any]:
    from palimind.agents import remote_relay

    session = _relay_session(request, session_id)
    _require(request, session.agent_id, "manage")
    return remote_relay.relay.stop_sfu(session_id)


@router.post("/relay/session/{session_id}/peer/start")
async def peer_start(
    request: Request, session_id: str, payload: VideoStartIn
) -> dict[str, Any]:
    from palimind.agents import remote_relay

    session = _relay_session(request, session_id)
    _require(request, session.agent_id, "manage")
    try:
        peer = await remote_relay.relay.start_peer(
            session_id,
            width=payload.width,
            height=payload.height,
            fps=payload.fps,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "peer": {
            key: value
            for key, value in peer.items()
            if key in ("sdp", "type", "ice", "codec", "width", "height", "fps")
        }
    }


@router.post("/relay/session/{session_id}/peer/answer")
async def peer_answer(
    request: Request, session_id: str, payload: SdpIn
) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    try:
        return await remote_relay.relay.set_peer_answer(session_id, payload.sdp)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/relay/session/{session_id}/peer/ice")
async def peer_ice(request: Request, session_id: str, payload: IceIn) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    try:
        return await remote_relay.relay.add_peer_ice(
            session_id,
            {
                "candidate": payload.candidate,
                "sdpMid": payload.sdpMid,
                "sdpMLineIndex": payload.sdpMLineIndex,
            },
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/relay/session/{session_id}/peer/frame")
async def peer_frame(request: Request, session_id: str) -> dict[str, Any]:
    from palimind.agents import remote_relay

    session = _relay_session(request, session_id)
    _require(request, session.agent_id, "manage")
    image = await request.body()
    try:
        return {"track": remote_relay.relay.push_peer_image(session_id, image)}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/relay/session/{session_id}/media/frame")
async def bundled_media_frame(request: Request, session_id: str) -> dict[str, Any]:
    from palimind.agents import media_engine

    session = _relay_session(request, session_id)
    _require(request, session.agent_id, "manage")
    image = await request.body()
    try:
        return {"published": media_engine.engine.push_video(session_id, image)}
    except media_engine.MediaEngineError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/relay/session/{session_id}/media/status")
def bundled_media_status(request: Request, session_id: str) -> dict[str, Any]:
    from palimind.agents import media_engine

    _relay_session(request, session_id)
    return {"media": media_engine.engine.status(session_id)}


@router.get("/relay/session/{session_id}/media.mjpeg")
def bundled_media_mjpeg(
    request: Request, session_id: str, after: int = 0, timeout: float = 1.0
) -> StreamingResponse:
    from palimind.agents import media_engine

    _relay_session(request, session_id)
    track = media_engine.engine.video(session_id)
    return StreamingResponse(
        track.stream(after=max(0, int(after or 0)), timeout=max(0.1, min(timeout, 5.0))),
        media_type=f"multipart/x-mixed-replace; boundary={media_engine.MJPEG_BOUNDARY}",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/relay/session/{session_id}/media.wav")
def bundled_media_wav(
    request: Request, session_id: str, seconds: float = 1.0
) -> Response:
    from palimind.agents import media_engine

    _relay_session(request, session_id)
    body = media_engine.engine.audio(session_id).wav(
        max(0.1, min(float(seconds or 1.0), 10.0))
    )
    return Response(
        content=body,
        media_type="audio/wav",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/relay/session/{session_id}/peer/status")
def peer_status(request: Request, session_id: str) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _relay_session(request, session_id)
    try:
        return {"peer": remote_relay.relay.peer_status(session_id)}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.websocket("/relay/session/{session_id}/ws")
async def relay_socket(websocket: WebSocket, session_id: str) -> None:
    from palimind.agents import remote_relay

    session = remote_relay.relay.get(session_id)
    if session is None:
        await websocket.close(code=4404)
        return
    token = str(websocket.query_params.get("relay_token") or "").strip()
    member = str(websocket.query_params.get("member") or "").strip()
    if token and not hmac.compare_digest(token, session.token):
        await websocket.close(code=4403)
        return
    if member and member != session.member:
        await websocket.close(code=4403)
        return
    try:
        agent = agent_service.get_agent(session.agent_id)
    except Exception:  # noqa: BLE001
        await websocket.close(code=4404)
        return
    role = _role_for(agent, member)
    if role != "owner" and ROLE_LEVELS.get(role, 0) < ROLE_LEVELS["view"]:
        await websocket.close(code=4403)
        return

    await websocket.accept()
    remote_relay.relay.add_peer(session_id, websocket)
    await websocket.send_json({"type": "ready", "session_id": session_id, "role": role})
    try:
        while True:
            message = await websocket.receive_json()
            kind = str(message.get("type") or "")
            payload = {key: value for key, value in message.items() if key != "type"}
            if kind == "ping":
                await websocket.send_json({"type": "pong"})
                continue
            if kind in ("offer", "answer"):
                if kind == "offer":
                    remote_relay.relay.set_offer(session_id, payload)
                else:
                    remote_relay.relay.set_answer(session_id, payload)
            elif kind == "ice":
                remote_relay.relay.add_ice(session_id, payload)
            elif kind == "frame":
                try:
                    data = base64.b64decode(str(message.get("data") or ""))
                except Exception:  # noqa: BLE001
                    await websocket.send_json({"type": "error", "error": "bad frame encoding"})
                    continue
                remote_relay.relay.add_frame(session_id, data)
            else:
                continue
            for peer in remote_relay.relay.peers_for(session_id):
                if peer is websocket:
                    continue
                try:
                    await peer.send_json({"type": kind, **payload})
                except Exception:  # noqa: BLE001 - a dead peer must not stop the loop
                    continue
    except WebSocketDisconnect:
        pass
    finally:
        remote_relay.relay.remove_peer(session_id, websocket)


@router.get("/connectors")
def remote_connectors(request: Request) -> dict[str, Any]:
    from palimind.agents import connectors

    _require_owner(request)
    return {
        "capabilities": connectors.registry.capabilities(),
        "connectors": connectors.registry.status(),
    }


@router.get("/accounts/status")
def accounts_status() -> dict[str, Any]:
    from palimind.agents import remote_relay

    return {
        "configured": remote_relay.accounts.configured(),
        "mode": remote_relay.accounts.mode(),
    }


@router.post("/accounts/redeem", status_code=201)
def redeem_account(request: Request, payload: AccountRedeemIn) -> dict[str, Any]:
    from palimind.agents import remote_relay

    try:
        return {"session": remote_relay.accounts.redeem(payload.code, payload.member)}
    except remote_relay.AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.post("/accounts/revoke")
def revoke_account(request: Request, payload: AccountTokenIn) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _require_owner(request)
    try:
        return remote_relay.accounts.revoke(payload.token)
    except remote_relay.AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.get("/accounts")
def list_accounts(request: Request) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _require_owner(request)
    return remote_relay.accounts.listing()


@router.post("/accounts/invite", status_code=201)
def create_account_invite(request: Request, payload: AccountInviteIn) -> dict[str, Any]:
    from palimind.agents import remote_relay

    _require_owner(request)
    try:
        return {"invite": remote_relay.accounts.invite(payload.email, payload.role)}
    except remote_relay.AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.post("/accounts/validate")
def validate_account(request: Request, payload: AccountTokenIn) -> dict[str, Any]:
    from palimind.agents import remote_relay

    try:
        return {"session": remote_relay.accounts.validate(payload.token)}
    except remote_relay.AccountError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc


@router.get("/agents/{agent_id}/browser/state")
def remote_browser_state(request: Request, agent_id: str) -> dict[str, Any]:
    from palimind.agents import browser_profiles
    from palimind.agents.tools.browser import tool as browser_tool

    _require(request, agent_id, "view")
    state = browser_tool.live_state(agent_id)
    profile = str(state.get("profile") or "shared")
    return {
        "browser": state,
        "profile": profile,
        "profiles": browser_profiles.list_profiles(),
        "tabs": browser_profiles.list_tabs(profile_id=profile, agent_id=agent_id),
        "takeovers": browser_profiles.list_takeovers(agent_id, status="pending"),
    }


def _remote_tab(request: Request, agent_id: str, tab_id: str) -> dict[str, Any]:
    from palimind.agents import browser_profiles

    _require(request, agent_id, "view")
    tab = browser_profiles.get_tab(tab_id)
    if tab is None:
        raise HTTPException(status_code=404, detail="Browser tab not found")
    return tab


@router.get("/agents/{agent_id}/browser/tabs/{tab_id}")
def remote_tab_state(request: Request, agent_id: str, tab_id: str) -> dict[str, Any]:
    from palimind.agents import browser_profiles

    tab = _remote_tab(request, agent_id, tab_id)
    return {"tab": tab, "control": browser_profiles.tab_controller(tab_id)}


@router.post("/agents/{agent_id}/browser/tabs/{tab_id}/claim")
def remote_tab_claim(request: Request, agent_id: str, tab_id: str) -> dict[str, Any]:
    from palimind.agents import browser_profiles

    _remote_tab(request, agent_id, tab_id)
    _require(request, agent_id, "manage")
    controller = _member(request) or "owner"
    control = browser_profiles.claim_tab_control(
        tab_id, controller, agent_id=agent_id
    )
    if control is None:
        raise HTTPException(status_code=409, detail="Tab is controlled by another viewer")
    return {"control": control}


@router.post("/agents/{agent_id}/browser/tabs/{tab_id}/release")
def remote_tab_release(request: Request, agent_id: str, tab_id: str) -> dict[str, Any]:
    from palimind.agents import browser_profiles

    _remote_tab(request, agent_id, tab_id)
    _require(request, agent_id, "manage")
    return {
        "released": browser_profiles.release_tab_control(
            tab_id, _member(request) or "owner"
        )
    }


@router.get("/agents/{agent_id}/browser/tabs/{tab_id}/frame")
def remote_tab_frame(request: Request, agent_id: str, tab_id: str) -> Response:
    from palimind.agents.tools.browser import tool as browser_tool

    _remote_tab(request, agent_id, tab_id)
    frame = browser_tool.live_frame_jpeg_tab(tab_id, 70)
    if not frame:
        return Response(status_code=204)
    return Response(
        content=frame,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/agents/{agent_id}/browser/tabs/{tab_id}/action")
async def remote_tab_action(
    request: Request, agent_id: str, tab_id: str
) -> dict[str, Any]:
    from palimind.agents import browser_profiles
    from palimind.agents.tools.browser import tool as browser_tool

    _remote_tab(request, agent_id, tab_id)
    _require(request, agent_id, "manage")
    control = browser_profiles.tab_controller(tab_id)
    caller = _member(request) or "owner"
    if control is not None and str(control.get("controller_id")) != caller:
        raise HTTPException(status_code=403, detail="This tab is controlled by another viewer")
    payload = await request.json()
    action = str(payload.pop("action", "") or "")
    return await asyncio.to_thread(browser_tool.human_action_tab, tab_id, action, payload)


@router.websocket("/agents/{agent_id}/browser/tabs/{tab_id}/live")
async def remote_tab_live(
    websocket: WebSocket, agent_id: str, tab_id: str, fps: int = 3
) -> None:
    from palimind.agents import browser_profiles
    from palimind.agents.tools.browser import tool as browser_tool

    member = str(websocket.query_params.get("member") or "").strip()
    try:
        agent = agent_service.get_agent(agent_id)
    except Exception:  # noqa: BLE001
        await websocket.close(code=4404)
        return
    role = _role_for(agent, member)
    level = 99 if role == "owner" else ROLE_LEVELS.get(role, 0)
    if level < ROLE_LEVELS["view"] or browser_profiles.get_tab(tab_id) is None:
        await websocket.close(code=4403)
        return
    await websocket.accept()
    await websocket.send_json(
        {"type": "ready", "mode": "tab", "tab_id": tab_id, "role": role}
    )
    interval = 1.0 / max(1, min(int(fps or 3), 10))
    try:
        while True:
            frame = await asyncio.to_thread(browser_tool.live_frame_jpeg_tab, tab_id, 70)
            if frame:
                await websocket.send_bytes(frame)
            await asyncio.sleep(interval)
    except (WebSocketDisconnect, RuntimeError):
        pass


@router.get("/agents/{agent_id}/browser/frame")
def remote_browser_frame(request: Request, agent_id: str) -> Response:
    from palimind.agents.tools.browser import tool as browser_tool

    _require(request, agent_id, "view")
    frame = browser_tool.live_frame_jpeg(70)
    if not frame:
        return Response(status_code=204)
    return Response(
        content=frame,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/agents/{agent_id}/browser/takeover")
def remote_browser_takeover(
    request: Request, agent_id: str, reason: str = ""
) -> dict[str, Any]:
    from palimind.agents import browser_profiles

    _require(request, agent_id, "view")
    takeover = browser_profiles.request_takeover(agent_id, reason=reason)
    return {"takeover": takeover}


@router.post("/agents/{agent_id}/browser/release")
def remote_browser_release(request: Request, agent_id: str) -> dict[str, Any]:
    from palimind.agents.tools.browser import tool as browser_tool

    _require(request, agent_id, "view")
    return {"control": browser_tool.release_control()}


@router.post("/agents/{agent_id}/browser/action")
async def remote_browser_action(
    request: Request, agent_id: str
) -> dict[str, Any]:
    from palimind.agents.tools.browser import tool as browser_tool

    _require(request, agent_id, "manage")
    payload = await request.json()
    action = str(payload.pop("action", "") or "")
    return await asyncio.to_thread(browser_tool.human_action, action, payload)


@router.websocket("/agents/{agent_id}/browser/live")
async def remote_browser_live(websocket: WebSocket, agent_id: str, fps: int = 3) -> None:
    from palimind.agents.tools.browser import tool as browser_tool

    member = str(websocket.query_params.get("member") or "").strip()
    try:
        agent = agent_service.get_agent(agent_id)
    except Exception:  # noqa: BLE001
        await websocket.close(code=4404)
        return
    role = _role_for(agent, member)
    level = 99 if role == "owner" else ROLE_LEVELS.get(role, 0)
    if level < ROLE_LEVELS["view"]:
        await websocket.close(code=4403)
        return
    await websocket.accept()
    await websocket.send_json(
        {"type": "ready", "mode": "browser", "agent_id": agent_id, "role": role}
    )
    interval = 1.0 / max(1, min(int(fps or 3), 10))
    try:
        while True:
            frame = await asyncio.to_thread(browser_tool.live_frame_jpeg, 70)
            if frame:
                await websocket.send_bytes(frame)
            await asyncio.sleep(interval)
    except (WebSocketDisconnect, RuntimeError):
        pass


@router.get("/desktop/status")
def desktop_status(request: Request) -> dict[str, Any]:
    from palimind import settings
    from palimind.agents import remote_desktop
    from palimind.agents.tools.desktop.driver import get_driver

    member = _member(request)
    visible = {row["id"] for row in _visible_agents(request)} if member else None
    sessions = [
        item
        for item in remote_desktop.gateway.list_sessions()
        if visible is None or item["agent_id"] in visible
    ]
    return {
        "enabled": bool(settings.DESKTOP_ENABLE),
        "driver": getattr(get_driver(), "backend", ""),
        "sessions": sessions,
    }


@router.post("/agents/{agent_id}/desktop/stream", status_code=201)
def start_desktop_stream(request: Request, agent_id: str) -> dict[str, Any]:
    from palimind import settings
    from palimind.agents import remote_desktop

    _require(request, agent_id, "manage")
    if not settings.DESKTOP_ENABLE:
        raise HTTPException(status_code=503, detail="Computer Use is disabled")
    try:
        session = remote_desktop.gateway.start(
            agent_id, actor=_member(request) or "owner"
        )
    except remote_desktop.RemoteDesktopError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"session": session}


@router.get("/desktop/stream/{session_id}")
def desktop_session(request: Request, session_id: str) -> dict[str, Any]:
    from palimind.agents import remote_desktop

    session = remote_desktop.gateway.get(session_id)
    _require(request, session.agent_id, "view")
    return {"session": session.to_dict()}


@router.delete("/desktop/stream/{session_id}")
def stop_desktop_stream(request: Request, session_id: str) -> dict[str, Any]:
    from palimind.agents import remote_desktop

    session = remote_desktop.gateway.get(session_id)
    _require(request, session.agent_id, "manage")
    return {"session": remote_desktop.gateway.stop(session_id)}


@router.post("/agents/{agent_id}/desktop/stop")
def stop_agent_desktop(request: Request, agent_id: str) -> dict[str, Any]:
    from palimind.agents import remote_desktop

    _require(request, agent_id, "manage")
    return {"stopped": remote_desktop.gateway.stop_agent(agent_id)}


@router.get("/desktop/stream/{session_id}/frame")
def desktop_frame(request: Request, session_id: str) -> Response:
    from palimind.agents import remote_desktop

    session = remote_desktop.gateway.get(session_id)
    _require(request, session.agent_id, "view")
    frame = remote_desktop.gateway.capture(session_id)
    if not frame:
        return Response(status_code=204)
    fmt = str(session.to_dict().get("format") or "png").lower()
    media_type = (
        "image/webp"
        if fmt == "webp"
        else "image/jpeg"
        if fmt in ("jpeg", "jpg")
        else "image/png"
    )
    return Response(
        content=frame,
        media_type=media_type,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.websocket("/desktop/stream/{session_id}/ws")
async def desktop_socket(
    websocket: WebSocket, session_id: str, mode: str = "viewer"
) -> None:
    from palimind.agents import remote_desktop

    session = remote_desktop.gateway.get(session_id)
    if session is None:
        await websocket.close(code=4404)
        return
    member = str(websocket.query_params.get("member") or "").strip()
    try:
        agent = agent_service.get_agent(session.agent_id)
    except Exception:  # noqa: BLE001
        await websocket.close(code=4404)
        return
    role = _role_for(agent, member)
    level = 99 if role == "owner" else ROLE_LEVELS.get(role, 0)
    desired = "host" if str(mode).lower() == "host" else "viewer"
    if desired == "host" and level < ROLE_LEVELS["manage"]:
        await websocket.close(code=4403)
        return
    if desired == "viewer" and level < ROLE_LEVELS["view"]:
        await websocket.close(code=4403)
        return

    await websocket.accept()
    if desired == "host":
        await websocket.send_json(
            {
                "type": "ready",
                "mode": "host",
                "session_id": session_id,
                "format": session.to_dict().get("format", "png"),
            }
        )
        try:
            while True:
                message = await websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    break
                data = message.get("bytes")
                if data is not None:
                    try:
                        fmt = str(session.to_dict().get("format") or "png").lower()
                        if fmt != "png":
                            data = remote_desktop.compress_frame(data, format=fmt)
                        stats = remote_desktop.desktop_hub.publish(session_id, data)
                    except remote_desktop.RemoteDesktopError as exc:
                        await websocket.send_json(
                            {"type": "error", "error": str(exc)}
                        )
                        continue
                    await websocket.send_json({"type": "frame", **stats})
                elif message.get("text"):
                    if "ping" in str(message["text"]):
                        await websocket.send_json({"type": "pong"})
        except WebSocketDisconnect:
            pass
        return

    queue = remote_desktop.desktop_hub.subscribe(session_id)
    await websocket.send_json(
        {
            "type": "ready",
            "mode": "viewer",
            "session_id": session_id,
            "format": session.to_dict().get("format", "png"),
        }
    )
    try:
        while True:
            frame = await queue.get()
            await websocket.send_bytes(frame)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        remote_desktop.desktop_hub.unsubscribe(session_id, queue)


@router.get("/events")
async def events(request: Request, once: bool = False) -> StreamingResponse:
    from palimind.agent_os.domain import events as ev
    from palimind.events import hub as event_hub
    from palimind.events import sse as event_sse
    from palimind.events import store as event_store

    member = _member(request)
    visible = {row["id"] for row in _visible_agents(request)} if member else None
    last_id = event_sse.last_event_id(request)
    queue = await event_hub.subscribe(ev.STREAM)

    def allowed(item: dict[str, Any]) -> bool:
        if visible is None:
            return True
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        agent_id = str(data.get("agent_id") or "")
        return bool(agent_id and agent_id in visible)

    async def generator() -> Any:
        sent = last_id
        try:
            if last_id:
                missed = await asyncio.to_thread(
                    event_store.replay, ev.STREAM, last_id, 2000
                )
                for item in missed:
                    sent = max(sent, int(item["event_id"]))
                    if allowed(item):
                        yield event_sse.format_event(item)
            if once:
                return
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                if int(item.get("event_id") or 0) <= sent:
                    continue
                sent = int(item["event_id"])
                if allowed(item):
                    yield event_sse.format_event(item)
        except asyncio.CancelledError:
            pass
        finally:
            await event_hub.unsubscribe(ev.STREAM, queue)

    return StreamingResponse(generator(), media_type="text/event-stream")


@router.get("/tasks")
def tasks(
    request: Request,
    agent_id: str = "",
    status: str = "",
    limit: int = 100,
) -> dict[str, Any]:
    if agent_id:
        _require(request, agent_id, "view")
    payload = work_service.list_tasks(agent_id=agent_id, status=status, limit=limit)
    member = _member(request)
    if member:
        visible = {row["id"] for row in _visible_agents(request)}
        payload["tasks"] = [
            task for task in payload["tasks"] if str(task.get("agent_id")) in visible
        ]
    return payload


@router.get("/reviews")
def reviews(
    request: Request, status: str = "", agent_id: str = "", kind: str = ""
) -> dict[str, Any]:
    if agent_id:
        _require(request, agent_id, "view")
    rows = review_service.list_reviews(status=status, agent_id=agent_id, kind=kind)
    member = _member(request)
    if member:
        visible = {row["id"] for row in _visible_agents(request)}
        rows = [row for row in rows if str(row.get("agent_id")) in visible]
    return {"reviews": rows}


@router.post("/reviews/{review_id}/approve")
def approve_review(
    request: Request, review_id: str, payload: ReviewDecisionIn
) -> dict[str, Any]:
    existing = review_store.require_review(review_id)
    run = run_store.get_run(existing.run_id)
    if run is not None:
        _require(request, run.agent_id, "manage")
    try:
        review = review_service.approve(
            review_id,
            scope=payload.scope,
            preference=payload.preference,
            edited_args=payload.args,
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"review": review.to_dict()}


@router.post("/reviews/{review_id}/block")
def block_review(
    request: Request, review_id: str, payload: ReviewDecisionIn
) -> dict[str, Any]:
    existing = review_store.require_review(review_id)
    run = run_store.get_run(existing.run_id)
    if run is not None:
        _require(request, run.agent_id, "manage")
    try:
        review = review_service.block(review_id, reason=payload.decision)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"review": review.to_dict()}


@router.post("/reviews/{review_id}/answer")
def answer_review(
    request: Request, review_id: str, payload: ReviewAnswerIn
) -> dict[str, Any]:
    existing = review_store.require_review(review_id)
    run = run_store.get_run(existing.run_id)
    if run is not None:
        _require(request, run.agent_id, "manage")
    try:
        review = review_service.answer(review_id, payload.answer)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"review": review.to_dict()}


@router.get("/agents/{agent_id}/roles")
def get_roles(request: Request, agent_id: str) -> dict[str, Any]:
    _require_owner(request)
    agent = agent_service.get_agent(agent_id)
    return {"agent_id": agent.id, "roles": dict(agent.remote_roles), "caller_role": "owner"}


@router.put("/agents/{agent_id}/roles")
def set_roles(request: Request, agent_id: str, payload: RoleMapIn) -> dict[str, Any]:
    _require_owner(request)
    agent = agent_service.get_agent(agent_id)
    roles = {
        str(member): str(value).lower()
        for member, value in payload.roles.items()
        if str(member).strip()
    }
    invalid = [value for value in roles.values() if value not in ROLE_LEVELS]
    if invalid:
        raise HTTPException(status_code=400, detail=f"Unknown role: {invalid[0]}")
    agent_service.update_agent(agent.id, {"remote_roles": roles})
    return {"agent_id": agent.id, "roles": roles, "caller_role": "owner"}
