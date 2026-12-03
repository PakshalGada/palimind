"""Global and per-stream Server-Sent Events endpoints."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from palimind.events import hub as event_hub
from palimind.events import sse as event_sse
from palimind.events import store as event_store

router = APIRouter(tags=["events"])


@router.get("/api/events")
async def events_stream(request: Request, once: bool = False):
    """Global SSE feed with persisted IDs and ``Last-Event-ID`` replay.

    ``once=true`` replays the missed range and closes (useful for clients that
    only need a catch-up snapshot).
    """
    last_id = event_sse.last_event_id(request)
    stream = "global"
    queue = await event_hub.subscribe(stream)

    async def generator():
        sent = last_id
        try:
            if last_id:
                missed = await asyncio.to_thread(event_store.replay, stream, last_id, 2000)
                for event in missed:
                    sent = max(sent, int(event["event_id"]))
                    yield event_sse.format_event(event)
            if once:
                return
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                if int(event.get("event_id") or 0) <= sent:
                    continue
                sent = int(event["event_id"])
                yield event_sse.format_event(event)
        except asyncio.CancelledError:
            pass
        finally:
            await event_hub.unsubscribe(stream, queue)

    return StreamingResponse(generator(), media_type="text/event-stream")


@router.get("/api/streams/{stream_id}/events")
async def stream_events(
    stream_id: str,
    request: Request,
    tail: bool = False,
):
    """Replay/attach to a per-turn SSE stream (``chat:<stream_id>``).

    The browser can reconnect with its last event id after a dropped
    connection; ``tail=true`` keeps the connection open for live events.
    """
    stream = stream_id if ":" in stream_id else f"chat:{stream_id}"
    last_id = event_sse.last_event_id(request)
    queue = await event_hub.subscribe(stream) if tail else None

    async def generator():
        sent = last_id
        try:
            missed = await asyncio.to_thread(event_store.replay, stream, last_id, 5000)
            for event in missed:
                sent = max(sent, int(event["event_id"]))
                yield event_sse.format_event(event)
            if not tail or queue is None:
                return
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except TimeoutError:
                    yield ": ping\n\n"
                    continue
                if int(event.get("event_id") or 0) <= sent:
                    continue
                sent = int(event["event_id"])
                yield event_sse.format_event(event)
        except asyncio.CancelledError:
            pass
        finally:
            if queue is not None:
                await event_hub.unsubscribe(stream, queue)

    return StreamingResponse(generator(), media_type="text/event-stream")
