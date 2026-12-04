"""Versioned remote-host contract.

This is the local-first Team API: the same authenticated host, addressed by a
small stable contract instead of the full v2 UI surface.  Capabilities are
advertised up front so a phone, browser or another computer can negotiate what
it supports without guessing.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from palimind.agent_os.domain.errors import AgentOSError
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat as chat_service
from palimind.agent_os.services import reviews as review_service
from palimind.agent_os.services import work as work_service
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
)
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
    }


@router.get("/agents")
def agents(include_archived: bool = False) -> dict[str, Any]:
    return {"agents": agent_service.list_agents(include_archived=include_archived)}


@router.get("/agents/{agent_id}/status")
def agent_status(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.get_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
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
        "latest_run": latest,
        "active_run": active,
    }


@router.get("/agents/{agent_id}/sessions")
def sessions(agent_id: str, limit: int = 50) -> dict[str, Any]:
    try:
        rows = chat_service.list_threads(agent_id, limit=limit)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"sessions": [thread.to_dict() for thread in rows]}


@router.post("/agents/{agent_id}/sessions", status_code=201)
def create_session(agent_id: str, payload: SessionIn) -> dict[str, Any]:
    try:
        thread = chat_service.create_thread(
            agent_id, title=payload.title, kind=payload.kind
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"session": thread.to_dict()}


@router.get("/sessions/{thread_id}/messages")
def messages(thread_id: str, limit: int = 200, before: str = "") -> dict[str, Any]:
    try:
        rows = chat_service.messages(thread_id, limit=limit, before=before)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"messages": [message.to_dict() for message in rows]}


@router.post("/sessions/{thread_id}/messages", status_code=202)
async def post_message(
    thread_id: str,
    payload: MessageIn,
    wait: bool = False,
) -> dict[str, Any]:
    try:
        thread = chat_service.get_thread(thread_id)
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


@router.get("/events")
async def events(request: Request, once: bool = False) -> StreamingResponse:
    from palimind.agent_os.api.v2 import events_stream

    return await events_stream(request, once=once)


@router.get("/tasks")
def tasks(
    agent_id: str = "",
    status: str = "",
    limit: int = 100,
) -> dict[str, Any]:
    return work_service.list_tasks(agent_id=agent_id, status=status, limit=limit)


@router.get("/reviews")
def reviews(status: str = "", agent_id: str = "", kind: str = "") -> dict[str, Any]:
    return {
        "reviews": review_service.list_reviews(
            status=status, agent_id=agent_id, kind=kind
        )
    }


@router.post("/reviews/{review_id}/approve")
def approve_review(review_id: str, payload: ReviewDecisionIn) -> dict[str, Any]:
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
def block_review(review_id: str, payload: ReviewDecisionIn) -> dict[str, Any]:
    try:
        review = review_service.block(review_id, reason=payload.decision)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"review": review.to_dict()}


@router.post("/reviews/{review_id}/answer")
def answer_review(review_id: str, payload: ReviewAnswerIn) -> dict[str, Any]:
    try:
        review = review_service.answer(review_id, payload.answer)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"review": review.to_dict()}
