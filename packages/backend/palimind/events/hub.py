"""Live subscriber fan-out for persisted SSE streams."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

from palimind.events import store

_COUNT_LIMIT = 1000


class StreamHub:
    def __init__(self, *, queue_size: int = 2000) -> None:
        self._subs: dict[str, set[asyncio.Queue]] = {}
        # A plain lock: the HTTP worker threads and the event loop both take
        # snapshots of subscribers.
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queue_size = max(10, int(queue_size or 2000))
        self._counts: dict[str, int] = {}

    async def publish(
        self,
        stream: str,
        event: dict[str, Any],
        *,
        persist: bool = True,
    ) -> dict[str, Any]:
        """Fan out an event; optionally persist it for reconnect replay.

        High-frequency frames (tokens) are published with ``persist=False``.
        They still reach live subscribers, but a turn writes one final answer
        instead of one SQLite row per token.
        """
        stream = str(stream)
        self._loop = asyncio.get_running_loop()
        if persist:
            stored = await asyncio.to_thread(store.append, stream, event)
            self._counts[stream] = self._counts.get(stream, 0) + 1
            if self._counts[stream] % 500 == 0:
                # Bound the log without blocking the producer's event loop.
                await asyncio.to_thread(store.prune, stream, 5000)
            if len(self._counts) > _COUNT_LIMIT:
                self._counts.pop(next(iter(self._counts)), None)
        else:
            stored = {**event, "stream": stream, "created_at": time.time()}
        with self._lock:
            queues = list(self._subs.get(stream, ()))
        for queue in queues:
            try:
                queue.put_nowait(stored)
            except asyncio.QueueFull:
                # A slow client must not block the producer. The event is in
                # the log, so that client can recover with Last-Event-ID.
                pass
        return stored

    def publish_threadsafe(
        self,
        stream: str,
        event: dict[str, Any],
        *,
        persist: bool = True,
    ) -> dict[str, Any]:
        """Publish from a worker thread (sync FastAPI endpoints).

        Persistence is synchronous so the event is in the replay log before
        the caller returns. Live fan-out is marshalled onto the event loop.
        """
        stream = str(stream)
        if persist:
            stored = store.append(stream, event)
            self._counts[stream] = self._counts.get(stream, 0) + 1
        else:
            stored = {**event, "stream": stream, "created_at": time.time()}
        with self._lock:
            queues = list(self._subs.get(stream, ()))
        loop = self._loop
        if loop is not None and loop.is_running():
            for queue in queues:
                loop.call_soon_threadsafe(self._put_nowait, queue, stored)
        return stored

    @staticmethod
    def _put_nowait(queue: asyncio.Queue, event: dict[str, Any]) -> None:
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            pass

    async def subscribe(self, stream: str) -> asyncio.Queue:
        self._loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=self._queue_size)
        with self._lock:
            self._subs.setdefault(str(stream), set()).add(queue)
        return queue

    async def unsubscribe(self, stream: str, queue: asyncio.Queue) -> None:
        with self._lock:
            queues = self._subs.get(str(stream))
            if not queues:
                return
            queues.discard(queue)
            if not queues:
                self._subs.pop(str(stream), None)

    async def has_subscribers(self, stream: str) -> bool:
        with self._lock:
            return bool(self._subs.get(str(stream)))


hub = StreamHub()
