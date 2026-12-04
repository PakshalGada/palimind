"""Multi-recipient delivery batching for Agent OS v2.

One request can be sent to several agents.  Each reply is a normal delivery;
when every sibling is terminal, one combined message starts a single parent
turn instead of waking the parent once per reply.
"""

from __future__ import annotations

import asyncio
from typing import Any

from palimind.agent_os.services import chat as chat_service
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import batches as batch_store
from palimind.agent_os.store import deliveries as delivery_store

TERMINAL = {"completed", "failed", "interrupted", "cancelled"}


def send_many(
    request_id: str,
    recipients: list[dict[str, str]],
    *,
    parent_agent_id: str,
    parent_thread_id: str,
    engine: Any | None = None,
) -> dict[str, Any]:
    request = str(request_id or "").strip()
    if not request:
        raise ValueError("request_id is required")
    if not recipients:
        raise ValueError("at least one recipient is required")
    batch_store.create_batch(
        request,
        parent_agent_id=parent_agent_id,
        parent_thread_id=parent_thread_id,
    )
    results: list[dict[str, Any]] = []
    for item in recipients:
        agent_id = str(item.get("agent_id") or "").strip()
        text = str(item.get("text") or "").strip()
        if not agent_id or not text:
            continue
        delivery = delivery_store.create(
            agent_id,
            text=text,
            client_message_id=f"{request}:{agent_id}",
        )
        batch_store.set_request(
            delivery["id"],
            request,
            parent_agent_id=parent_agent_id,
            parent_thread_id=parent_thread_id,
        )
        try:
            try:
                asyncio.get_running_loop()
                sent = chat_service.send_message(
                    agent_id,
                    text,
                    delivery=delivery,
                    wait=False,
                    engine=engine,
                )
            except RuntimeError:
                async def _send(
                    agent_id: str = agent_id,
                    text: str = text,
                    delivery: dict[str, Any] = delivery,
                    engine: Any = engine,
                ) -> dict[str, Any]:
                    value = chat_service.send_message(
                        agent_id,
                        text,
                        delivery=delivery,
                        wait=False,
                        engine=engine,
                    )
                    task = value.get("task")
                    if isinstance(task, asyncio.Task):
                        await task
                    return value

                sent = asyncio.run(_send())
            results.append(
                {
                    "agent_id": agent_id,
                    "delivery_id": delivery["id"],
                    "run_id": str(getattr(sent.get("run"), "id", "") or ""),
                    "task": sent.get("task"),
                }
            )
        except Exception as exc:  # noqa: BLE001 - one recipient must not stop the request
            delivery_store.mark_terminal(
                delivery["id"], "failed", error=str(exc)
            )
            results.append(
                {
                    "agent_id": agent_id,
                    "delivery_id": delivery["id"],
                    "run_id": "",
                    "error": str(exc),
                }
            )
    return {"request_id": request, "deliveries": results}


def on_delivery_terminal(delivery_id: str) -> dict[str, Any] | None:
    meta = batch_store.get_request(delivery_id)
    if meta is None:
        return None
    request_id = str(meta.get("request_id") or "")
    if not request_id:
        return None
    siblings = batch_store.deliveries_for_request(request_id)
    if not siblings or any(str(item.get("status")) not in TERMINAL for item in siblings):
        return None
    if not batch_store.claim_batch(request_id):
        return None
    lines = ["[Batched replies]"]
    for item in siblings:
        agent = agent_store.get_agent(str(item.get("agent_id") or ""))
        name = agent.label if agent is not None else str(item.get("agent_id") or "agent")
        status = str(item.get("status") or "")
        body = str(item.get("answer") or item.get("error") or "(no answer)").strip()
        lines.append(f"- {name}: {status} — {body[:2000]}")
    text = "\n".join(lines)
    parent_agent_id = str(meta.get("parent_agent_id") or "")
    parent_thread_id = str(meta.get("parent_thread_id") or "")
    try:
        try:
            asyncio.get_running_loop()
            running = True
        except RuntimeError:
            running = False

        if running:
            result = chat_service.send_message(
                parent_agent_id,
                text,
                thread_id=parent_thread_id,
                client_message_id=f"batch:{request_id}",
                wait=False,
            )
        else:
            async def _send_parent() -> dict[str, Any]:
                sent = chat_service.send_message(
                    parent_agent_id,
                    text,
                    thread_id=parent_thread_id,
                    client_message_id=f"batch:{request_id}",
                    wait=False,
                )
                task = sent.get("task")
                if isinstance(task, asyncio.Task):
                    await task
                return sent

            result = asyncio.run(_send_parent())
        run_id = str(getattr(result.get("run"), "id", "") or "")
        batch_store.finish_batch(request_id, parent_run_id=run_id)
        return {"request_id": request_id, "run_id": run_id, "text": text}
    except Exception as exc:  # noqa: BLE001 - keep the batch state inspectable
        batch_store.finish_batch(request_id)
        return {"request_id": request_id, "error": str(exc), "text": text}


def status(request_id: str) -> dict[str, Any]:
    batch = batch_store.get_batch(request_id) or {}
    return {"batch": batch, "deliveries": batch_store.deliveries_for_request(request_id)}


__all__ = ["on_delivery_terminal", "send_many", "status"]
