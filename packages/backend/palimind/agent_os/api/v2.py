"""HTTP surface for Agent OS (``/api/v2``).

The v1 agent router stays mounted during the cutover.  This router owns the
new contract only; it never imports the legacy API module.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse

from palimind.agent_os.api import dto
from palimind.agent_os.compat import legacy_import, v1_adapter
from palimind.agent_os.compat.legacy_import import MigrationError
from palimind.agent_os.daemon import daemon
from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import AgentOSError
from palimind.agent_os.engine.provider import provider_status
from palimind.agent_os.engine.tools import tool_inventory
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import chat as chat_service
from palimind.agent_os.services import control_room as control_room_service
from palimind.agent_os.services import desk as desk_service
from palimind.agent_os.services import groups as group_service
from palimind.agent_os.services import memory as memory_service
from palimind.agent_os.services import policy as policy_service
from palimind.agent_os.services import read_models
from palimind.agent_os.services import reviews as review_service
from palimind.agent_os.services import routines as routine_service
from palimind.agent_os.services import sections as section_service
from palimind.agent_os.services import teach as teach_service
from palimind.agent_os.services import triggers as trigger_service
from palimind.agent_os.services import usage as usage_service
from palimind.agent_os.services import work as work_service
from palimind.agent_os.store import reviews as review_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import schema as schema_store
from palimind.agent_os.store import triggers as trigger_store
from palimind.agent_os.triggers import engine as trigger_engine

router = APIRouter(prefix="/api/v2", tags=["agent-os"])


def _raise(exc: Exception) -> None:
    if isinstance(exc, AgentOSError):
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    raise exc


@router.get("/health")
def health() -> dict[str, Any]:
    try:
        description = schema_store.describe()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "schema": description,
        "providers": provider_status(),
        "active_runs": chat_service.active_runs(),
        "flags": v1_adapter.flag_state(),
    }


@router.get("/compat/status")
def compat_status() -> dict[str, Any]:
    return v1_adapter.migration_status()


@router.get("/migration/status")
def migration_status() -> dict[str, Any]:
    return v1_adapter.migration_status()


@router.get("/providers")
def providers() -> dict[str, Any]:
    from palimind.agent_os.services import model_catalog

    return {"providers": provider_status(), "accounts": model_catalog.accounts.list_accounts()}


@router.get("/providers/runtimes")
def provider_runtimes() -> dict[str, Any]:
    from palimind.agent_os.services import runtime_updates

    return {"runtimes": runtime_updates.status()}


@router.post("/providers/runtimes/{provider_id}/check")
def check_provider_runtime(provider_id: str) -> dict[str, Any]:
    from palimind.agent_os.services import runtime_updates

    try:
        return {"runtime": runtime_updates.probe(provider_id)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/providers/runtimes/{provider_id}/update")
def update_provider_runtime(
    provider_id: str, payload: dto.RuntimeUpdateIn
) -> dict[str, Any]:
    from palimind.agent_os.services import runtime_updates

    try:
        result = runtime_updates.update(provider_id, dry_run=payload.dry_run)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return {"result": result}


@router.get("/models")
async def models(provider: str = "") -> dict[str, Any]:
    from palimind.agent_os.services import model_catalog

    try:
        return await model_catalog.catalog(provider)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/provider-accounts")
def provider_accounts(provider: str = "") -> dict[str, Any]:
    from palimind.agent_os.services import model_catalog

    return {"accounts": model_catalog.accounts.list_accounts(provider)}


@router.post("/provider-accounts", status_code=201)
def create_provider_account(payload: dto.ProviderAccountIn) -> dict[str, Any]:
    from palimind.agent_os.services import model_catalog

    try:
        account = model_catalog.accounts.create_account(
            payload.provider,
            payload.label,
            base_url=payload.base_url,
            api_key=payload.api_key,
            default_model=payload.default_model,
            models=payload.models,
            env=payload.env,
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"account": account}


@router.patch("/provider-accounts/{account_id}")
def update_provider_account(
    account_id: str, payload: dto.ProviderAccountUpdateIn
) -> dict[str, Any]:
    from palimind.agent_os.services import model_catalog

    account = model_catalog.accounts.update_account(
        account_id, **{key: value for key, value in dto.dump(payload).items() if value is not None}
    )
    if account is None:
        raise HTTPException(status_code=404, detail=f"Account not found: {account_id}")
    return {"account": account}


@router.delete("/provider-accounts/{account_id}")
def delete_provider_account(account_id: str) -> dict[str, Any]:
    from palimind.agent_os.services import model_catalog

    return {
        "deleted": model_catalog.accounts.delete_account(account_id),
        "account_id": account_id,
    }


# ── control room and inbox ───────────────────────────────────────────────


@router.get("/control-room")
def control_room() -> dict[str, Any]:
    return control_room_service.control_room()


@router.get("/inbox")
def inbox() -> dict[str, Any]:
    return control_room_service.inbox()


# ── work graph ───────────────────────────────────────────────────────────


@router.get("/work")
def all_work(
    agent_id: str = "",
    goal_id: str = "",
    status: str = "",
    origin: str = "",
    limit: int = 100,
    cursor: str = "",
) -> dict[str, Any]:
    return work_service.list_tasks(
        agent_id=agent_id,
        goal_id=goal_id,
        status=status,
        origin=origin,
        limit=limit,
        cursor=cursor,
    )


@router.get("/agents/{agent_id}/goals")
def list_agent_goals(
    agent_id: str,
    status: str = "",
    limit: int = 100,
    cursor: str = "",
) -> dict[str, Any]:
    return work_service.list_goals(agent_id=agent_id, status=status, limit=limit, cursor=cursor)


@router.post("/agents/{agent_id}/goals", status_code=201)
def create_agent_goal(agent_id: str, payload: dto.GoalCreateIn) -> dict[str, Any]:
    try:
        goal = work_service.create_goal(agent_id, dto.dump(payload))
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"goal": goal}


@router.get("/goals")
def list_all_goals(
    agent_id: str = "",
    status: str = "",
    limit: int = 100,
    cursor: str = "",
) -> dict[str, Any]:
    return work_service.list_goals(agent_id=agent_id, status=status, limit=limit, cursor=cursor)


@router.get("/goals/{goal_id}")
def get_goal(goal_id: str) -> dict[str, Any]:
    try:
        return {"goal": work_service.get_goal(goal_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.patch("/goals/{goal_id}")
def update_goal(goal_id: str, payload: dto.GoalUpdateIn) -> dict[str, Any]:
    try:
        goal = work_service.update_goal(goal_id, dto.dump(payload))
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"goal": goal}


@router.post("/goals/{goal_id}/pause")
def pause_goal(goal_id: str) -> dict[str, Any]:
    try:
        return {"goal": work_service.pause_goal(goal_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/goals/{goal_id}/resume")
def resume_goal(goal_id: str) -> dict[str, Any]:
    try:
        return {"goal": work_service.resume_goal(goal_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/goals/{goal_id}/complete")
def complete_goal(goal_id: str) -> dict[str, Any]:
    try:
        return {"goal": work_service.complete_goal(goal_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.delete("/goals/{goal_id}")
def delete_goal(goal_id: str) -> dict[str, Any]:
    try:
        return work_service.delete_goal(goal_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/agents/{agent_id}/tasks")
def list_agent_tasks(
    agent_id: str,
    status: str = "",
    goal_id: str = "",
    origin: str = "",
    limit: int = 100,
    cursor: str = "",
) -> dict[str, Any]:
    return work_service.list_tasks(
        agent_id=agent_id,
        goal_id=goal_id,
        status=status,
        origin=origin,
        limit=limit,
        cursor=cursor,
    )


@router.post("/agents/{agent_id}/tasks", status_code=201)
def create_agent_task(agent_id: str, payload: dto.TaskCreateIn) -> dict[str, Any]:
    try:
        task = work_service.create_task(agent_id, dto.dump(payload))
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"task": task}


@router.get("/tasks/{task_id}")
def get_task(task_id: str) -> dict[str, Any]:
    try:
        return {"task": work_service.get_task(task_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.patch("/tasks/{task_id}")
def update_task(task_id: str, payload: dto.TaskUpdateIn) -> dict[str, Any]:
    try:
        task = work_service.update_task(task_id, dto.dump(payload))
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"task": task}


@router.post("/tasks/{task_id}/run", status_code=202)
async def run_task(task_id: str, wait: bool = False) -> dict[str, Any]:
    try:
        if wait:
            return await work_service.run_task_and_wait(task_id)
        return work_service.run_task(task_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/tasks/{task_id}/stop")
def stop_task(task_id: str) -> dict[str, Any]:
    try:
        return {"task": work_service.stop_task(task_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/tasks/{task_id}/close")
def close_task(task_id: str) -> dict[str, Any]:
    try:
        return {"task": work_service.close_task(task_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/tasks/{task_id}/reopen")
def reopen_task(task_id: str) -> dict[str, Any]:
    try:
        return {"task": work_service.reopen_task(task_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/tasks/{task_id}/reassign")
def reassign_task(task_id: str, payload: dto.ReassignIn) -> dict[str, Any]:
    try:
        return {"task": work_service.reassign_task(task_id, payload.agent_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


# ── triggers ─────────────────────────────────────────────────────────────


@router.get("/agents/{agent_id}/triggers")
def list_agent_triggers(agent_id: str, enabled: bool | None = None) -> dict[str, Any]:
    try:
        agent_service.get_agent(agent_id)
        triggers = trigger_service.list_triggers(agent_id, enabled=enabled)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"triggers": triggers}


@router.post("/agents/{agent_id}/triggers", status_code=201)
def create_agent_trigger(agent_id: str, payload: dto.TriggerCreateIn) -> dict[str, Any]:
    try:
        trigger = trigger_service.create_trigger(agent_id, dto.dump(payload))
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"trigger": trigger}


@router.get("/agents/{agent_id}/routines")
def list_routines(agent_id: str) -> dict[str, Any]:
    try:
        return {"routines": routine_service.list_routines(agent_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/agents/{agent_id}/routines", status_code=201)
def create_routine(agent_id: str, payload: dto.TriggerCreateIn) -> dict[str, Any]:
    try:
        return {"routine": routine_service.create_routine(agent_id, dto.dump(payload))}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/routines/feed")
def routine_feed(request: Request) -> dict[str, Any]:
    base = str(request.base_url).rstrip("/")
    return {"url": routine_service.feed_url(base)}


@router.post("/routines/feed")
def create_routine_feed(request: Request, rotate: bool = False) -> dict[str, Any]:
    base = str(request.base_url).rstrip("/")
    routine_service.feed_token(rotate=rotate)
    return {"url": routine_service.feed_url(base)}


@router.delete("/routines/feed")
def remove_routine_feed() -> dict[str, Any]:
    return {"url": None, "removed": routine_service.clear_feed_token()}


@router.get("/routines/{routine_id}")
def get_routine(routine_id: str) -> dict[str, Any]:
    try:
        return {"routine": routine_service.get_routine(routine_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.patch("/routines/{routine_id}")
def update_routine(routine_id: str, payload: dto.TriggerUpdateIn) -> dict[str, Any]:
    try:
        return {"routine": routine_service.update_routine(routine_id, dto.dump(payload))}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.delete("/routines/{routine_id}")
def delete_routine(routine_id: str) -> dict[str, Any]:
    try:
        return routine_service.delete_routine(routine_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/routines/{routine_id}/run", status_code=202)
def run_routine(routine_id: str, source: str = "test") -> dict[str, Any]:
    try:
        task = routine_service.run_now(routine_id, source=source)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    if task is None:
        raise HTTPException(status_code=409, detail="Routine is paused or already running")
    return {"task": task}


@router.post("/routines/{routine_id}/pause")
def pause_routine(routine_id: str) -> dict[str, Any]:
    return {"routine": routine_service.set_paused(routine_id, True)}


@router.post("/routines/{routine_id}/resume")
def resume_routine(routine_id: str) -> dict[str, Any]:
    return {"routine": routine_service.set_paused(routine_id, False)}


@router.get("/routines/{routine_id}/runs")
def routine_runs(routine_id: str, limit: int = 50) -> dict[str, Any]:
    try:
        return {"runs": routine_service.run_history(routine_id, limit=limit)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/routines/{routine_id}/flows")
def routine_flows(routine_id: str) -> dict[str, Any]:
    return {"flows": routine_service.list_flows(routine_id)}


@router.post("/routines/{routine_id}/flows", status_code=201)
def add_routine_flow(routine_id: str, payload: dto.RoutineFlowIn) -> dict[str, Any]:
    try:
        return {"flow": routine_service.add_flow(routine_id, payload.target_agent_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.delete("/routines/{routine_id}/flows/{target_agent_id}")
def remove_routine_flow(routine_id: str, target_agent_id: str) -> dict[str, Any]:
    return routine_service.remove_flow(routine_id, target_agent_id)


@router.get("/triggers/{trigger_id}/receipts")
def trigger_receipts(trigger_id: str, limit: int = 100) -> dict[str, Any]:
    from palimind.agent_os.store import routines as routine_store

    return {"receipts": routine_store.list_webhook_receipts(trigger_id, limit=limit)}


@router.get("/triggers/upcoming")
def upcoming_triggers(limit: int = 20) -> dict[str, Any]:
    return {"triggers": trigger_service.list_triggers(enabled=True)[:limit]}


@router.get("/triggers/{trigger_id}")
def get_trigger(trigger_id: str) -> dict[str, Any]:
    try:
        return {"trigger": trigger_service.trigger_view(trigger_store.require_trigger(trigger_id))}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.patch("/triggers/{trigger_id}")
def update_trigger(trigger_id: str, payload: dto.TriggerUpdateIn) -> dict[str, Any]:
    try:
        return {"trigger": trigger_service.update_trigger(trigger_id, dto.dump(payload))}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.delete("/triggers/{trigger_id}")
def delete_trigger(trigger_id: str) -> dict[str, Any]:
    try:
        return trigger_service.delete_trigger(trigger_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/triggers/{trigger_id}/run", status_code=202)
async def run_trigger(trigger_id: str) -> dict[str, Any]:
    try:
        task = trigger_service.run_now(trigger_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"task": task}


@router.post("/triggers/{trigger_id}/disable")
def disable_trigger(trigger_id: str) -> dict[str, Any]:
    try:
        return {"trigger": trigger_service.set_enabled(trigger_id, False)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/triggers/{trigger_id}/enable")
def enable_trigger(trigger_id: str) -> dict[str, Any]:
    try:
        return {"trigger": trigger_service.set_enabled(trigger_id, True)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/triggers/{trigger_id}/history")
def trigger_history(trigger_id: str, limit: int = 50) -> dict[str, Any]:
    try:
        return trigger_service.history(trigger_id, limit=limit)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/triggers/{trigger_id}/webhook")
async def trigger_webhook(
    trigger_id: str,
    request: Request,
    x_palimind_signature: str = Header(default=""),
    x_palimind_delivery: str = Header(default=""),
) -> dict[str, Any]:
    body = await request.body()
    status, payload = trigger_service.handle_webhook(
        trigger_id,
        body,
        signature=x_palimind_signature,
        delivery_id=x_palimind_delivery,
    )
    if status >= 400:
        raise HTTPException(status_code=status, detail=payload.get("error", "webhook rejected"))
    return payload


@router.post("/events/emit")
async def emit_event(payload: dto.EventEmitIn) -> dict[str, Any]:
    tasks = trigger_service.fire_event(
        payload.event_type, payload.payload, event_id=payload.event_id
    )
    return {"tasks": tasks}


@router.get("/daemon/status")
def daemon_status() -> dict[str, Any]:
    return {"daemon": daemon.status().as_dict(), "engine": trigger_engine.status()}


# ── desk and teach ───────────────────────────────────────────────────────


@router.get("/agents/{agent_id}/desk")
def agent_desk(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.get_agent(agent_id)
        return desk_service.view(agent)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/agents/{agent_id}/desk/frame")
async def agent_desk_frame(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.get_agent(agent_id)
        return await desk_service.frame_async(agent)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/agents/{agent_id}/desk/actions")
def agent_desk_actions(agent_id: str, limit: int = 100) -> dict[str, Any]:
    try:
        agent_service.get_agent(agent_id)
        return {"actions": desk_service.actions(agent_id, limit=limit)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/agents/{agent_id}/desk/actions", status_code=201)
def record_desk_action(agent_id: str, payload: dto.DeskActionIn) -> dict[str, Any]:
    try:
        agent_service.get_agent(agent_id)
        action = desk_service.record_action(
            agent_id,
            kind=payload.kind,
            action=payload.action,
            target=payload.target,
            detail=payload.detail,
            args={**payload.args, "tool": payload.args.get("tool") or payload.action},
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"action": action}


@router.post("/agents/{agent_id}/desk/takeover")
def desk_takeover(agent_id: str) -> dict[str, Any]:
    try:
        agent_service.get_agent(agent_id)
        return {"state": desk_service.takeover(agent_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/agents/{agent_id}/desk/release")
def desk_release(agent_id: str) -> dict[str, Any]:
    try:
        agent_service.get_agent(agent_id)
        return {"state": desk_service.release(agent_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/agents/{agent_id}/desk/stop")
def desk_stop(agent_id: str) -> dict[str, Any]:
    try:
        agent_service.get_agent(agent_id)
        return {"state": desk_service.stop(agent_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/agents/{agent_id}/teach")
def list_teach_sessions(agent_id: str) -> dict[str, Any]:
    try:
        agent_service.get_agent(agent_id)
        return {"sessions": teach_service.list_sessions(agent_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/agents/{agent_id}/teach/start", status_code=201)
def start_teach(agent_id: str, payload: dto.TeachStartIn | None = None) -> dict[str, Any]:
    request = payload or dto.TeachStartIn()
    try:
        return {"session": teach_service.start_recording(agent_id, title=request.title)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/teach/{session_id}")
def get_teach(session_id: str) -> dict[str, Any]:
    try:
        return {"session": teach_service.get_session(session_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.patch("/teach/{session_id}")
def update_teach(session_id: str, payload: dto.TeachUpdateIn) -> dict[str, Any]:
    try:
        session = teach_service.get_session(session_id)
        if payload.title is not None:
            from palimind.agent_os.store import teach as teach_store

            session = teach_store.update_session(session_id, title=payload.title)
        if payload.draft is not None:
            session = teach_service.update_draft(session_id, payload.draft)
        return {"session": session}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/teach/{session_id}/stop")
def stop_teach(session_id: str) -> dict[str, Any]:
    try:
        return {"session": teach_service.stop_recording(session_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/teach/{session_id}/dry-run")
def dry_run_teach(session_id: str) -> dict[str, Any]:
    try:
        return teach_service.dry_run(session_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/teach/{session_id}/save")
def save_teach(session_id: str) -> dict[str, Any]:
    try:
        return teach_service.save_skill(session_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/teach/{session_id}/replay")
async def replay_teach(session_id: str, payload: dto.TeachReplayIn | None = None) -> dict[str, Any]:
    request = payload or dto.TeachReplayIn()
    try:
        return await teach_service.replay(session_id, dry_run_only=request.dry_run)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/agents/{agent_id}/side-questions")
async def side_question(agent_id: str, payload: dto.SideQuestionIn) -> dict[str, Any]:
    try:
        from palimind.agent_os.services import side_questions as side_service

        return await side_service.ask(agent_id, payload.question, earlier=payload.earlier)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


# ── groups ───────────────────────────────────────────────────────────────


@router.get("/groups")
def list_groups(agent_id: str = "", kind: str = "") -> dict[str, Any]:
    return {"groups": group_service.list_groups(agent_id, kind=kind)}


@router.post("/groups", status_code=201)
def create_group(payload: dto.GroupCreateIn) -> dict[str, Any]:
    try:
        return {"group": group_service.create_group(dto.dump(payload))}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/groups/{group_id}")
def get_group(group_id: str) -> dict[str, Any]:
    try:
        return {"group": group_service.get_group(group_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.patch("/groups/{group_id}")
def update_group(group_id: str, payload: dto.GroupUpdateIn) -> dict[str, Any]:
    try:
        return {"group": group_service.update_group(group_id, dto.dump(payload))}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.delete("/groups/{group_id}")
def delete_group(group_id: str) -> dict[str, Any]:
    try:
        return group_service.delete_group(group_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/groups/{group_id}/members", status_code=201)
def add_group_member(group_id: str, payload: dto.GroupMemberIn) -> dict[str, Any]:
    try:
        return {"group": group_service.add_member(group_id, payload.agent_id, role=payload.role)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.delete("/groups/{group_id}/members/{agent_id}")
def remove_group_member(group_id: str, agent_id: str) -> dict[str, Any]:
    try:
        return {"group": group_service.remove_member(group_id, agent_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/groups/{group_id}/messages")
def group_messages(group_id: str, limit: int = 100) -> dict[str, Any]:
    try:
        return {"messages": group_service.list_messages(group_id, limit=limit)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/groups/{group_id}/messages", status_code=201)
def post_group_message(group_id: str, payload: dto.GroupMessageIn) -> dict[str, Any]:
    try:
        return {"message": group_service.post_message(group_id, dto.dump(payload))}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/groups/{group_id}/dispatch", status_code=201)
def dispatch_group_message(group_id: str, payload: dto.GroupMessageIn) -> dict[str, Any]:
    try:
        return group_service.dispatch_message(group_id, dto.dump(payload))
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/groups/{group_id}/timeline")
def group_timeline(group_id: str, limit: int = 100) -> dict[str, Any]:
    try:
        return group_service.timeline(group_id, limit=limit)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/groups/{group_id}/route")
def route_group_message(group_id: str, payload: dto.GroupRouteIn) -> dict[str, Any]:
    try:
        return {"route": group_service.route_message(group_id, dto.dump(payload))}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/groups/{group_id}/tasks")
def group_tasks(group_id: str) -> dict[str, Any]:
    try:
        return {"tasks": group_service.list_group_tasks(group_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/groups/{group_id}/tasks", status_code=201)
def create_group_task(group_id: str, payload: dto.GroupTaskIn) -> dict[str, Any]:
    try:
        return {"task": group_service.create_group_task(group_id, dto.dump(payload))}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/groups/{group_id}/stop")
def stop_group(group_id: str) -> dict[str, Any]:
    try:
        return group_service.stop_channel(group_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/groups/{group_id}/resume")
def resume_group(group_id: str) -> dict[str, Any]:
    try:
        return group_service.resume_channel(group_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/groups/{group_id}/archive")
def archive_group(group_id: str) -> dict[str, Any]:
    try:
        return group_service.archive_channel(group_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/groups/{group_id}/restore")
def restore_group(group_id: str) -> dict[str, Any]:
    try:
        return group_service.restore_channel(group_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/groups/{group_id}/read")
def mark_group_read(group_id: str, payload: dto.GroupReadIn) -> dict[str, Any]:
    try:
        return {
            "position": group_service.mark_read(
                group_id, payload.member_id, payload.last_message_id
            )
        }
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/groups/{group_id}/reads")
def group_reads(group_id: str) -> dict[str, Any]:
    try:
        return {"positions": group_service.read_positions(group_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/groups/{group_id}/tasks/{task_id}/assign")
def assign_group_task(group_id: str, task_id: str, payload: dto.AssignTaskIn) -> dict[str, Any]:
    try:
        return {
            "task": group_service.assign_task(
                group_id,
                task_id,
                payload.agent_id,
                expected_revision=payload.expected_revision,
            )
        }
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/groups/{group_id}/tasks/{task_id}/reassign")
def reassign_group_task(
    group_id: str, task_id: str, payload: dto.AssignTaskIn
) -> dict[str, Any]:
    try:
        return {
            "task": group_service.reassign_channel_task(
                group_id,
                task_id,
                payload.agent_id,
                expected_revision=payload.expected_revision,
            )
        }
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/tasks/{task_id}/handoff", status_code=201)
def handoff_task(task_id: str, payload: dto.HandoffIn) -> dict[str, Any]:
    try:
        return group_service.handoff(task_id, dto.dump(payload))
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


# ── memory ───────────────────────────────────────────────────────────────


@router.get("/agents/{agent_id}/memory")
def list_memory(
    agent_id: str,
    status: str = "",
    scope: str = "",
    type: str = "",
    limit: int = 100,
) -> dict[str, Any]:
    try:
        return {
            "memory": memory_service.list_memory(
                agent_id, status=status, scope=scope, type=type, limit=limit
            ),
            "learning": memory_service.learning_queue(agent_id),
        }
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/agents/{agent_id}/memory", status_code=201)
def create_memory(agent_id: str, payload: dto.MemoryCreateIn) -> dict[str, Any]:
    try:
        return {"memory": memory_service.create_memory(agent_id, dto.dump(payload))}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.patch("/memory/{memory_id}")
def update_memory(memory_id: str, payload: dto.MemoryUpdateIn) -> dict[str, Any]:
    try:
        return {"memory": memory_service.update_memory(memory_id, dto.dump(payload))}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.delete("/memory/{memory_id}")
def delete_memory(memory_id: str) -> dict[str, Any]:
    try:
        return memory_service.delete_memory(memory_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/memory/{memory_id}/confirm")
def confirm_memory(memory_id: str) -> dict[str, Any]:
    try:
        return {"memory": memory_service.confirm_memory(memory_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/memory/{memory_id}/dismiss")
def dismiss_memory(memory_id: str) -> dict[str, Any]:
    try:
        return memory_service.dismiss_memory(memory_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/agents/{agent_id}/memory/consolidate")
def consolidate_memory(agent_id: str) -> dict[str, Any]:
    try:
        return memory_service.consolidate(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/reviews")
def list_reviews(
    status: str = "",
    kind: str = "",
    agent_id: str = "",
    limit: int = 100,
) -> dict[str, Any]:
    return {
        "reviews": review_service.list_reviews(
            status=status, kind=kind, agent_id=agent_id, limit=limit
        )
    }


@router.get("/reviews/{review_id}")
def get_review(review_id: str) -> dict[str, Any]:
    review = review_store.get_review(review_id)
    if review is None:
        raise HTTPException(status_code=404, detail=f"Review not found: {review_id}")
    return {"review": read_models.review_view(review)}


@router.post("/reviews/{review_id}/approve")
def approve_review(review_id: str, payload: dto.ReviewDecisionIn | None = None) -> dict[str, Any]:
    request = payload or dto.ReviewDecisionIn()
    try:
        review = review_service.approve(
            review_id,
            scope=request.scope,
            decision=request.decision,
            preference=request.preference,
            edited_args=request.args,
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"review": read_models.review_view(review)}


@router.post("/reviews/{review_id}/block")
def block_review(review_id: str, payload: dto.ReviewDecisionIn | None = None) -> dict[str, Any]:
    request = payload or dto.ReviewDecisionIn()
    try:
        review = review_service.block(review_id, reason=request.decision)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"review": read_models.review_view(review)}


@router.post("/reviews/{review_id}/answer")
def answer_review(review_id: str, payload: dto.ReviewAnswerIn) -> dict[str, Any]:
    try:
        review = review_service.answer(review_id, payload.answer)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"review": read_models.review_view(review)}


@router.post("/reviews/{review_id}/changes")
def changes_review(review_id: str, payload: dto.ReviewDecisionIn | None = None) -> dict[str, Any]:
    request = payload or dto.ReviewDecisionIn()
    try:
        review = review_service.changes(review_id, decision=request.decision)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"review": read_models.review_view(review)}


# ── agents ───────────────────────────────────────────────────────────────


@router.get("/agents")
def list_agents(include_archived: bool = False) -> dict[str, Any]:
    return {
        "agents": agent_service.list_agents(include_archived=include_archived),
        "next_cursor": None,
    }


@router.get("/agents/export")
def export_agents_route(ids: str = "", include_memories: bool = True) -> Response:
    from palimind.agents import agent_archive

    try:
        payload = agent_archive.export_agents(
            [item for item in ids.split(",") if item.strip()],
            include_memories=include_memories,
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return Response(
        content=payload,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="palimind-agents.zip"'},
    )


@router.get("/agents/{agent_id}/template")
def export_agent_template(agent_id: str) -> Response:
    from palimind.agents import agent_archive

    try:
        payload = agent_archive.export_template(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return Response(
        content=payload,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="palimind-agent.zip"'},
    )


@router.post("/agents/import", status_code=201)
async def import_agents_route(
    request: Request,
    conflict: str = "rename",
    template: bool = False,
) -> dict[str, Any]:
    from palimind.agents import agent_archive

    try:
        payload = await request.body()
        return agent_archive.import_agents(
            payload, conflict=conflict, template=template
        )
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, agent_archive.ArchiveError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _raise(exc)
    return {}


@router.post("/agents/import/preview")
async def preview_import_route(
    request: Request,
    conflict: str = "rename",
    template: bool = False,
) -> dict[str, Any]:
    from palimind.agents import agent_archive

    try:
        payload = await request.body()
        return agent_archive.preview_import(
            payload, conflict=conflict, template=template
        )
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, agent_archive.ArchiveError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _raise(exc)
    return {}


@router.post("/agents/transfer/pull")
def transfer_pull(payload: dto.TransferIn) -> dict[str, Any]:
    from palimind.agent_os.services import transfer

    try:
        return transfer.pull(
            payload.url,
            payload.token,
            agent_ids=payload.agent_ids,
            conflict=payload.conflict,
            dry_run=payload.dry_run,
        )
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, transfer.TransferError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _raise(exc)
    return {}


@router.post("/agents/transfer/push")
def transfer_push(payload: dto.TransferIn) -> dict[str, Any]:
    from palimind.agent_os.services import transfer

    try:
        return transfer.push(
            payload.url,
            payload.token,
            agent_ids=payload.agent_ids,
            conflict=payload.conflict,
            include_memories=payload.include_memories,
        )
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, transfer.TransferError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        _raise(exc)
    return {}


@router.post("/agents", status_code=201)
def create_agent(payload: dto.AgentCreateIn) -> dict[str, Any]:
    try:
        agent = agent_service.create_agent(dto.dump(payload))
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"agent": agent.to_dict(), "readiness": agent_service.readiness(agent)}


@router.post("/agents/import-legacy")
def import_legacy(payload: dto.LegacyImportIn | None = None) -> dict[str, Any]:
    request = payload or dto.LegacyImportIn()
    try:
        return legacy_import.import_legacy(
            dry_run=request.dry_run, update_existing=request.update_existing
        )
    except MigrationError as exc:
        raise HTTPException(
            status_code=500,
            detail={"error": str(exc), "report": exc.report},
        ) from exc
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/agents/{agent_id}")
def get_agent(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.get_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"agent": agent_service.agent_summary(agent)}


@router.patch("/agents/{agent_id}")
def update_agent(agent_id: str, payload: dto.AgentUpdateIn) -> dict[str, Any]:
    try:
        agent = agent_service.update_agent(agent_id, dto.dump(payload))
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"agent": agent.to_dict(), "readiness": agent_service.readiness(agent)}


@router.post("/agents/{agent_id}/archive")
def archive_agent(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.archive_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"agent": agent.to_dict()}


@router.post("/agents/{agent_id}/restore")
def restore_agent(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.restore_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"agent": agent.to_dict()}


@router.post("/agents/{agent_id}/hide")
def hide_agent(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.hide_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"agent": agent.to_dict()}


@router.post("/agents/{agent_id}/unhide")
def unhide_agent(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.unhide_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"agent": agent.to_dict()}


@router.get("/agents-hidden")
def hidden_agents() -> dict[str, Any]:
    return {"agents": agent_service.list_hidden()}


@router.get("/agent-sections")
def list_agent_sections() -> dict[str, Any]:
    return {"sections": section_service.list_sections()}


@router.post("/agent-sections", status_code=201)
def create_agent_section(payload: dto.SectionIn) -> dict[str, Any]:
    try:
        return {"section": section_service.create_section(payload.name, sort_order=payload.sort_order)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.patch("/agent-sections/{section_id}")
def rename_agent_section(section_id: str, payload: dto.SectionIn) -> dict[str, Any]:
    try:
        return {"section": section_service.rename_section(section_id, payload.name)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.delete("/agent-sections/{section_id}")
def delete_agent_section(section_id: str) -> dict[str, Any]:
    try:
        return section_service.delete_section(section_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/agents/{agent_id}/section")
def assign_agent_section(agent_id: str, payload: dto.SectionAssignIn) -> dict[str, Any]:
    try:
        return {"agent": section_service.assign_agent(agent_id, payload.section_id)}
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.delete("/agents/{agent_id}")
def delete_agent(agent_id: str) -> dict[str, Any]:
    try:
        deleted = agent_service.delete_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Agent not found: {agent_id}")
    return {"deleted": True, "agent_id": agent_id}


@router.get("/agents/{agent_id}/home")
def agent_home(agent_id: str) -> dict[str, Any]:
    try:
        return agent_service.home(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/agents/{agent_id}/readiness")
def agent_readiness(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.get_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return agent_service.readiness(agent)


@router.get("/agents/{agent_id}/settings")
def agent_settings(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.get_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {
        "agent": agent.to_dict(),
        "readiness": agent_service.readiness(agent),
        "policy": policy_service.settings(agent),
        "usage": usage_service.summary(agent),
        "memory": memory_service.list_memory(agent_id),
        "capabilities": {
            "tools": tool_inventory(agent),
        },
    }


@router.get("/agents/{agent_id}/policy")
def agent_policy(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.get_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return policy_service.settings(agent)


@router.patch("/agents/{agent_id}/policy")
def update_agent_policy(agent_id: str, payload: dto.PolicyUpdateIn) -> dict[str, Any]:
    try:
        agent = agent_service.get_agent(agent_id)
        agent = policy_service.set_policy(agent, dto.dump(payload))
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return policy_service.settings(agent)


@router.get("/agents/{agent_id}/policy/rules")
def agent_policy_rules(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.get_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"rules": policy_service.rules_for_agent(agent)}


@router.post("/agents/{agent_id}/policy/rules", status_code=201)
def add_agent_policy_rule(agent_id: str, payload: dto.PolicyRuleIn) -> dict[str, Any]:
    try:
        agent = agent_service.get_agent(agent_id)
        rule = policy_service.add_rule(agent, dto.dump(payload))
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"rule": rule}


@router.get("/agents/{agent_id}/audit")
def agent_audit(agent_id: str, limit: int = 100) -> dict[str, Any]:
    from palimind.agent_os.store import policy as policy_store

    return {"audit": policy_store.list_audit(agent_id, limit=limit)}


@router.get("/agents/{agent_id}/usage")
def agent_usage(agent_id: str) -> dict[str, Any]:
    try:
        agent = agent_service.get_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return usage_service.summary(agent)


@router.get("/agents/{agent_id}/runs")
def agent_runs(agent_id: str, limit: int = 50) -> dict[str, Any]:
    try:
        agent_service.get_agent(agent_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"runs": [run.to_dict() for run in run_store.list_runs(agent_id, limit=limit)]}


# ── threads and chat ─────────────────────────────────────────────────────


@router.get("/agents/{agent_id}/threads")
def list_threads(agent_id: str, limit: int = 50) -> dict[str, Any]:
    try:
        threads = chat_service.list_threads(agent_id, limit=limit)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"threads": [thread.to_dict() for thread in threads]}


@router.post("/agents/{agent_id}/threads", status_code=201)
def create_thread(agent_id: str, payload: dto.ThreadCreateIn | None = None) -> dict[str, Any]:
    request = payload or dto.ThreadCreateIn()
    try:
        thread = chat_service.create_thread(agent_id, title=request.title, kind=request.kind)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"thread": thread.to_dict()}


@router.get("/threads/{thread_id}")
def get_thread(thread_id: str) -> dict[str, Any]:
    try:
        thread = chat_service.get_thread(thread_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"thread": thread.to_dict()}


@router.get("/threads/{thread_id}/messages")
def list_messages(thread_id: str, limit: int = 200, before: str = "") -> dict[str, Any]:
    try:
        thread = chat_service.get_thread(thread_id)
        messages = chat_service.messages(thread_id, limit=limit, before=before)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {
        "thread": thread.to_dict(),
        "messages": [message.to_dict() for message in messages],
    }


@router.get("/threads/{thread_id}/messages/{message_id}/reactions")
def message_reactions(thread_id: str, message_id: str) -> dict[str, Any]:
    try:
        item = chat_service.message(thread_id, message_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {
        "message_id": item.id,
        "reactions": chat_service.reaction_summary(item),
        "raw": item.reactions,
    }


@router.post("/threads/{thread_id}/messages/{message_id}/reactions", status_code=201)
def add_message_reaction(
    thread_id: str, message_id: str, payload: dto.ReactionIn
) -> dict[str, Any]:
    try:
        return chat_service.react(
            thread_id,
            message_id,
            payload.emoji,
            actor_kind=payload.actor_kind,
            actor_id=payload.actor_id,
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.delete("/threads/{thread_id}/messages/{message_id}/reactions")
def remove_message_reaction(
    thread_id: str,
    message_id: str,
    emoji: str,
    actor_kind: str = "user",
    actor_id: str = "local-user",
) -> dict[str, Any]:
    try:
        return chat_service.unreact(
            thread_id,
            message_id,
            emoji,
            actor_kind=actor_kind,
            actor_id=actor_id,
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/threads/{thread_id}/messages", status_code=202)
async def post_message(
    thread_id: str,
    payload: dto.MessageIn,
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
            client_message_id=payload.client_message_id,
        )
        task = result.get("task")
        if wait and isinstance(task, asyncio.Task):
            await task
            run = run_store.get_run(str(result["run"].id)) or result["run"]
            return {
                "run": run.to_dict(),
                "thread": result["thread"].to_dict(),
                "message": result["message"].to_dict(),
                "messages": [
                    message.to_dict()
                    for message in chat_service.messages(thread_id=result["thread"].id)
                ],
            }
        if isinstance(task, asyncio.Task):
            # Keep the task referenced only by the service registry.
            del task
        return {
            "run_id": str(result["run"].id),
            "thread": result["thread"].to_dict(),
            "message": result["message"].to_dict(),
        }
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.post("/agents/{agent_id}/messages", status_code=202)
async def post_agent_message(
    agent_id: str,
    payload: dto.MessageIn,
    wait: bool = False,
) -> dict[str, Any]:
    try:
        result = chat_service.send_message(
            agent_id,
            payload.text,
            thread_id=payload.thread_id,
            wait=True,
            attachments=payload.attachments,
            client_message_id=payload.client_message_id,
        )
        if wait:
            task = result.get("task")
            if isinstance(task, asyncio.Task):
                await task
            run = run_store.get_run(str(result["run"].id)) or result["run"]
            return {
                "run": run.to_dict(),
                "thread": result["thread"].to_dict(),
                "message": result["message"].to_dict(),
                "messages": [
                    message.to_dict()
                    for message in chat_service.messages(thread_id=result["thread"].id)
                ],
            }
        return {
            "run_id": str(result["run"].id),
            "thread": result["thread"].to_dict(),
            "message": result["message"].to_dict(),
        }
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


# ── runs ─────────────────────────────────────────────────────────────────


@router.get("/runs/{run_id}")
def get_run(run_id: str) -> dict[str, Any]:
    run = run_store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
    return {"run": run.to_dict()}


@router.post("/runs/{run_id}/stop")
def stop_run(run_id: str) -> dict[str, Any]:
    try:
        run = chat_service.stop_run(run_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {"run": run.to_dict()}


@router.get("/runs/{run_id}/timeline")
def run_timeline(run_id: str) -> dict[str, Any]:
    from palimind.agent_os.services import traces as trace_service

    run = run_store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
    return {"timeline": trace_service.timeline(run)}


@router.get("/threads/{thread_id}/turns")
def thread_turns(thread_id: str, limit: int = 100) -> dict[str, Any]:
    from palimind.agent_os.services import traces as trace_service

    try:
        thread = chat_service.get_thread(thread_id)
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    runs = run_store.list_runs(thread_id=thread_id, limit=limit)
    return {
        "thread_id": thread.id,
        "turns": [trace_service.timeline(run) for run in reversed(runs)],
    }


@router.get("/runs/{run_id}/events")
def run_events(run_id: str) -> dict[str, Any]:
    run = run_store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
    return {"run_id": run_id, "trace": run.trace}


# ── events ───────────────────────────────────────────────────────────────


@router.post("/messages/multi", status_code=202)
def send_multi_message(payload: dto.MultiRecipientIn) -> dict[str, Any]:
    from palimind.agent_os.services import mailbox

    try:
        result = mailbox.send_many(
            payload.request_id,
            payload.recipients,
            parent_agent_id=payload.parent_agent_id,
            parent_thread_id=payload.parent_thread_id,
        )
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {
        "request_id": result["request_id"],
        "deliveries": [
            {
                "agent_id": item["agent_id"],
                "delivery_id": item["delivery_id"],
                "run_id": item.get("run_id", ""),
                "error": item.get("error", ""),
            }
            for item in result["deliveries"]
        ],
    }


@router.get("/messages/multi/{request_id}")
def multi_message_status(request_id: str) -> dict[str, Any]:
    from palimind.agent_os.services import mailbox

    return mailbox.status(request_id)


@router.get("/deliveries")
def list_deliveries(
    agent_id: str = "", status: str = "", thread_id: str = "", limit: int = 100
) -> dict[str, Any]:
    return {
        "deliveries": chat_service.list_deliveries(
            agent_id, status=status, thread_id=thread_id, limit=limit
        )
    }


@router.get("/deliveries/{delivery_id}")
def get_delivery(delivery_id: str) -> dict[str, Any]:
    from palimind.agent_os.store import deliveries as delivery_store

    delivery = delivery_store.get(delivery_id)
    if delivery is None:
        raise HTTPException(status_code=404, detail="Delivery not found")
    return {"delivery": delivery}


@router.post("/deliveries/{delivery_id}/retry", status_code=202)
async def retry_delivery(delivery_id: str, wait: bool = False) -> dict[str, Any]:
    try:
        if wait:
            result = await chat_service.retry_delivery_and_wait(delivery_id)
            return {
                "run": result["run"].to_dict(),
                "delivery": result["delivery"],
                "thread": result["thread"].to_dict(),
                "message": result["message"].to_dict(),
            }
        result = chat_service.retry_delivery(delivery_id)
        return {
            "run_id": str(result["run"].id),
            "delivery": result.get("delivery"),
            "thread": result["thread"].to_dict(),
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        _raise(exc)
    return {}


@router.get("/events")
async def events_stream(request: Request, once: bool = False) -> StreamingResponse:
    """Persisted Agent OS feed with Last-Event-ID replay."""
    from palimind.events import hub as event_hub
    from palimind.events import sse as event_sse
    from palimind.events import store as event_store

    last_id = event_sse.last_event_id(request)
    queue = await event_hub.subscribe(ev.STREAM)

    async def generator() -> AsyncIterator[str]:
        sent = last_id
        try:
            if last_id:
                missed = await asyncio.to_thread(
                    event_store.replay, ev.STREAM, last_id, 2000
                )
                for item in missed:
                    sent = max(sent, int(item["event_id"]))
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
                yield event_sse.format_event(item)
        except asyncio.CancelledError:
            pass
        finally:
            await event_hub.unsubscribe(ev.STREAM, queue)

    return StreamingResponse(generator(), media_type="text/event-stream")


# ── misc ─────────────────────────────────────────────────────────────────


@router.get("/ids/{kind}")
def new_id(kind: str) -> dict[str, str]:
    """Generate an id for clients that optimistically render a new object."""
    return {"id": ids.new_id(kind)}


__all__ = ["router"]
