"""Desk service: workspace, browser/desktop session, action log and takeover."""

from __future__ import annotations

import asyncio
import base64
import io
from typing import Any

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain.models import Agent, utc_now
from palimind.agent_os.services import read_models
from palimind.agent_os.store import desk as desk_store
from palimind.agent_os.store import teach as teach_store

_SECRET_WORDS = ("password", "passwd", "secret", "token", "api_key", "apikey", "otp")


def _publish(event_type: str, data: dict[str, Any]) -> None:
    try:
        ev.publish_sync(event_type, data)
    except Exception:  # noqa: BLE001
        pass


def _desktop_enabled() -> bool:
    try:
        from palimind import settings

        return bool(settings.DESKTOP_ENABLE)
    except Exception:  # noqa: BLE001
        return False


def _browser_profile(agent: Agent) -> dict[str, Any]:
    try:
        from palimind.agents import browser_profiles

        profiles = browser_profiles.list_profiles()
        wanted = str(agent.capabilities.desk_profile or "shared")
        match = next(
            (item for item in profiles if item.get("id") == wanted or item.get("name") == wanted),
            None,
        )
        return {
            "id": (match or {}).get("id", wanted),
            "name": (match or {}).get("name", wanted),
            "tabs": browser_profiles.list_tabs(agent_id=agent.id),
        }
    except Exception:  # noqa: BLE001
        return {"id": agent.capabilities.desk_profile, "name": agent.capabilities.desk_profile, "tabs": []}


def state(agent_id: str) -> dict[str, Any]:
    return desk_store.get_state(agent_id)


def view(agent: Agent) -> dict[str, Any]:
    desk_state = desk_store.get_state(agent.id)
    actions = desk_store.list_actions(agent.id, limit=80)
    workspace = read_models.workspace_view(agent)
    frame_path = desk_store.last_frame(agent.id)
    return {
        "agent_id": agent.id,
        "state": desk_state,
        "desktop": {
            "enabled": _desktop_enabled(),
            "state": desk_state.get("state"),
            "takeover": desk_state.get("takeover"),
        },
        "browser": _browser_profile(agent),
        "frame": (
            {"available": bool(frame_path), "path": frame_path}
            if frame_path
            else {"available": False, "path": ""}
        ),
        "actions": actions,
        "workspace": workspace,
        "artifacts": workspace.get("artifacts", []),
        "open_files": workspace.get("files", []),
    }


def _safe(value: Any, limit: int = 240) -> str:
    text = str(value or "").strip()
    if any(word in text.lower() for word in _SECRET_WORDS):
        return "***"
    return text if len(text) <= limit else text[:limit] + "…"


def _redact_args(args: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    secret_args = any(
        any(word in str(key).lower() for word in _SECRET_WORDS)
        or any(word in str(value).lower() for word in _SECRET_WORDS)
        for key, value in (args or {}).items()
    )
    for key, value in (args or {}).items():
        text = str(key).lower()
        if (
            secret_args
            or any(word in text for word in _SECRET_WORDS)
            or any(word in str(value).lower() for word in _SECRET_WORDS)
        ):
            out[key] = "***"
        else:
            out[key] = _safe(value)
    return out


def _action_for_tool(tool: str, args: dict[str, Any], result: Any) -> dict[str, Any] | None:
    name = str(tool or "").lower()
    if not any(token in name for token in ("browser", "desktop")):
        return None
    kind = "browser" if "browser" in name else "desktop"
    action = str(args.get("action") or name)
    target = str(
        args.get("url")
        or args.get("target")
        or args.get("ref")
        or args.get("app")
        or args.get("window_id")
        or ""
    )
    output = str(getattr(result, "output", "") or "")
    error = str(getattr(result, "error", "") or "")
    return {
        "kind": kind,
        "action": action,
        "target": _safe(target),
        "detail": _safe(error or output),
        "args": _redact_args(
            {key: value for key, value in args.items() if key not in ("coords", "region")}
        ),
        "ok": bool(getattr(result, "ok", not error)),
    }

def record_action(
    agent_id: str,
    *,
    run_id: str = "",
    kind: str = "desk",
    action: str = "",
    target: str = "",
    detail: str = "",
    screenshot: str = "",
    args: dict[str, Any] | None = None,
) -> dict[str, Any]:
    row = desk_store.add_action(
        agent_id,
        run_id=run_id,
        kind=kind,
        action=action,
        target=_safe(target),
        detail=_safe(detail),
        screenshot=screenshot,
    )
    _publish(ev.DESK_ACTION, row)
    recording = teach_store.active_recording(agent_id)
    if recording is not None:
        teach_store.append_action(
            recording["id"],
            {
                **row,
                "tool": str((args or {}).get("tool") or action or kind),
                "args": _redact_args(args or {}),
            },
        )
    return row


def record_tool_action(agent: Agent, run_id: str, tool: str, args: dict[str, Any], result: Any) -> None:
    step = _action_for_tool(tool, args, result)
    if step is None:
        return
    record_action(
        agent.id,
        run_id=run_id,
        kind=step["kind"],
        action=step["action"],
        target=step["target"],
        detail=step["detail"],
        args={"tool": tool, **dict(step.get("args") or {})},
    )


def takeover(agent_id: str, *, reason: str = "") -> dict[str, Any]:
    desk_state = desk_store.set_state(
        agent_id, state="waiting", takeover="user", detail=reason or "User takeover"
    )
    try:
        from palimind.agents import browser_profiles

        pending = browser_profiles.request_takeover(agent_id, reason=reason)
        if pending.get("id"):
            browser_profiles.accept_takeover(str(pending["id"]))
    except Exception:  # noqa: BLE001
        pass
    record_action(agent_id, kind="desk", action="takeover", target="desk", detail=reason)
    _publish(ev.DESK_TAKEOVER, {"agent_id": agent_id, "state": "user", **desk_state})
    return desk_store.get_state(agent_id)


def release(agent_id: str) -> dict[str, Any]:
    desk_state = desk_store.set_state(
        agent_id, state="idle", takeover="agent", detail="Released to agent"
    )
    record_action(agent_id, kind="desk", action="release", target="desk", detail="")
    _publish(ev.DESK_TAKEOVER, {"agent_id": agent_id, "state": "agent", **desk_state})
    return desk_store.get_state(agent_id)


def stop(agent_id: str) -> dict[str, Any]:
    desk_state = desk_store.set_state(
        agent_id, state="stopped", takeover="agent", detail="Global stop"
    )
    try:
        from palimind.agents.tools.desktop.client import get_client

        client = get_client()
        client.stop()
    except Exception:  # noqa: BLE001
        pass
    record_action(agent_id, kind="desk", action="stop", target="desk", detail="Global stop")
    _publish(ev.DESK_TAKEOVER, {"agent_id": agent_id, "state": "stopped", **desk_state})
    return desk_store.get_state(agent_id)


def _capture_frame(agent: Agent) -> dict[str, Any]:
    if not _desktop_enabled():
        return {"available": False, "error": "Computer use is disabled."}
    try:
        from PIL import Image

        from palimind.agents.tools.desktop.client import get_client

        envelope = get_client().screenshot()
        if not envelope.get("ok"):
            return {"available": False, "error": str(envelope.get("error") or "capture failed")}
        data = envelope.get("data") or {}
        path = str(data.get("path") or "")
        if not path:
            return {"available": False, "error": "capture returned no path"}
        with Image.open(path) as image:
            preview = image.convert("RGB")
            preview.thumbnail((1000, 1000))
            buffer = io.BytesIO()
            preview.save(buffer, format="PNG")
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        return {
            "available": True,
            "path": path,
            "image": f"data:image/png;base64,{encoded}",
            "width": preview.width,
            "height": preview.height,
            "captured_at": utc_now(),
        }
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "error": str(exc)}


def frame(agent: Agent) -> dict[str, Any]:
    desk_state = desk_store.get_state(agent.id)
    if desk_state.get("state") == "stopped":
        return {"available": False, "error": "Desk is stopped. Resume desktop control in Settings."}
    captured = _capture_frame(agent)
    if captured.get("available"):
        record_action(
            agent.id,
            kind="desktop",
            action="screenshot",
            target="desk",
            detail="Frame captured",
            screenshot=str(captured.get("path") or ""),
        )
        _publish(ev.DESK_FRAME, {"agent_id": agent.id, **captured})
    return captured


async def frame_async(agent: Agent) -> dict[str, Any]:
    return await asyncio.to_thread(frame, agent)


def actions(agent_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
    return desk_store.list_actions(agent_id, limit=limit)


def reset_for_tests() -> None:
    return None


__all__ = [
    "actions",
    "frame",
    "frame_async",
    "record_action",
    "record_tool_action",
    "release",
    "state",
    "stop",
    "takeover",
    "view",
]
