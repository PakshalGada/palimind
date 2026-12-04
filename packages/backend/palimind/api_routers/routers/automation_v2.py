"""Loopback automation API for Agent OS v2.

Local scripts and bridges can list agents, send an idempotent message, read a
delivery, and run a routine.  The routes are loopback-only and still use the
per-install bearer token enforced by the main app middleware.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat as chat_service
from palimind.agent_os.services import routines as routine_service
from palimind.agent_os.store import deliveries as delivery_store

router = APIRouter(prefix="/api/automation/v2", tags=["automation"])


def _loopback(request: Request) -> None:
    client = request.client
    host = str(client.host) if client is not None else "testclient"
    if host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        raise HTTPException(status_code=403, detail="automation API is loopback-only")


class AutomationMessageIn(BaseModel):
    text: str
    client_message_id: str = ""
    wait: bool = False


@router.get("/agents")
def agents(request: Request) -> dict[str, Any]:
    _loopback(request)
    return {"agents": agent_service.list_agents(include_archived=False)}


@router.post("/agents/{agent_id}/messages", status_code=202)
async def send_message(
    request: Request, agent_id: str, payload: AutomationMessageIn
) -> dict[str, Any]:
    _loopback(request)
    try:
        result = chat_service.send_message(
            agent_id,
            payload.text,
            wait=True,
            client_message_id=payload.client_message_id,
        )
        task = result.get("task")
        if payload.wait and isinstance(task, asyncio.Task):
            await task
        run = result.get("run")
        return {
            "run_id": getattr(run, "id", result.get("run_id")),
            "thread": result["thread"].to_dict(),
            "message": result["message"].to_dict(),
            "delivery": result.get("delivery"),
        }
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/deliveries/{delivery_id}")
def delivery(request: Request, delivery_id: str) -> dict[str, Any]:
    _loopback(request)
    item = delivery_store.get(delivery_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Delivery not found")
    return {"delivery": item}


@router.post("/routines/{routine_id}/run", status_code=202)
def run_routine(request: Request, routine_id: str, source: str = "script") -> dict[str, Any]:
    """Run a routine on behalf of a local script.

    ``source`` defaults to ``script`` so routine history shows where a run came
    from; bridges may pass ``webhook`` or ``test`` instead.
    """
    _loopback(request)
    try:
        task = routine_service.run_now(routine_id, source=source)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if task is None:
        raise HTTPException(status_code=409, detail="Routine is paused or already running")
    return {"task": task}
