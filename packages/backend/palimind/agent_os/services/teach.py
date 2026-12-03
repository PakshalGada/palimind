"""Teach service: record semantic actions, draft a skill, dry-run and replay."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain.models import Agent
from palimind.agent_os.domain.policy import evaluate_action
from palimind.agent_os.engine.tools import workspace_root
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import policy as policy_service
from palimind.agent_os.store import teach as teach_store

_SECRET_WORDS = ("password", "passwd", "secret", "token", "api_key", "apikey", "otp")
_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_EMAIL_RE = re.compile(r"\b[^@\s]+@[^@\s]+\.[^@\s]+\b")
_SKIP_ACTIONS = {"screenshot", "stop", "takeover", "release"}


def _publish(event_type: str, data: dict[str, Any]) -> None:
    try:
        ev.publish_sync(event_type, data)
    except Exception:  # noqa: BLE001
        pass


def start_recording(agent_id: str, *, title: str = "") -> dict[str, Any]:
    agent_service.get_agent(agent_id)
    existing = teach_store.active_recording(agent_id)
    if existing is not None:
        return existing
    session = teach_store.create_session(agent_id, title=title or "Taught workflow")
    _publish(ev.WORK_CHANGED, {"scope": "teach", "id": session["id"], "status": "recording"})
    return session


def get_session(session_id: str) -> dict[str, Any]:
    return teach_store.require_session(session_id)


def list_sessions(agent_id: str = "", *, limit: int = 100) -> list[dict[str, Any]]:
    return teach_store.list_sessions(agent_id, limit=limit)


def _permissions(tool: str, action: str) -> tuple[tuple[str, ...], bool]:
    name = f"{tool} {action}".lower()
    if "browser" in name and any(word in name for word in ("click", "type", "fill", "submit")):
        return ("input",), False
    if "browser" in name or "network" in name or "fetch" in name:
        return ("network",), False
    if "desktop" in name and any(word in name for word in ("act", "click", "type", "key")):
        return ("input",), False
    if "desktop" in name:
        return ("screen",), False
    return ("fs-read",), False


def _value_for(step: dict[str, Any]) -> str:
    raw_args = step.get("args")
    args: dict[str, Any] = raw_args if isinstance(raw_args, dict) else {}
    for key in ("value", "text", "query", "url", "key"):
        if args.get(key) not in (None, ""):
            return str(args[key])
    return str(step.get("target") or "")


def build_draft(session: dict[str, Any]) -> dict[str, Any]:
    steps: list[dict[str, Any]] = []
    variables: dict[str, Any] = {}
    counter = 0
    for action in session.get("actions") or []:
        if not isinstance(action, dict):
            continue
        if str(action.get("action") or "").lower() in _SKIP_ACTIONS:
            continue
        raw_args = action.get("args")
        args: dict[str, Any] = raw_args if isinstance(raw_args, dict) else {}
        tool = str(args.get("tool") or action.get("action") or "desk")
        value = _value_for(action)
        sensitive = (
            value == "***"
            or any(word in value.lower() for word in _SECRET_WORDS)
            or any(
                any(word in str(key).lower() for word in _SECRET_WORDS)
                for key in (args or {})
            )
        )
        variable = ""
        display_value = value
        requires_input = False
        if value:
            if sensitive:
                counter += 1
                variable = f"secret_{counter}"
                variables[variable] = {"type": "secret", "example": "***"}
                display_value = "***"
                requires_input = True
            elif _DATE_RE.fullmatch(value):
                counter += 1
                variable = f"date_{counter}"
                variables[variable] = {"type": "date", "example": value}
                display_value = f"{{{variable}}}"
            elif _EMAIL_RE.fullmatch(value):
                counter += 1
                variable = f"email_{counter}"
                variables[variable] = {"type": "email", "example": value}
                display_value = f"{{{variable}}}"
            elif value.startswith("/"):
                counter += 1
                variable = f"path_{counter}"
                variables[variable] = {"type": "path", "example": value}
                display_value = f"{{{variable}}}"
            elif str(action.get("action") or "").lower() in ("type", "type_text", "fill", "set_value"):
                counter += 1
                variable = f"input_{counter}"
                variables[variable] = {"type": "text", "example": value}
                display_value = f"{{{variable}}}"
        steps.append(
            {
                "id": f"step_{len(steps) + 1}",
                "tool": tool,
                "action": str(action.get("action") or tool),
                "kind": str(action.get("kind") or "desk"),
                "target": str(action.get("target") or ""),
                "value": display_value,
                "variable": variable,
                "requires_input": requires_input,
                "sensitive": sensitive,
                "args": {
                    key: ("***" if sensitive else item)
                    for key, item in args.items()
                    if key != "tool"
                },
                "at": action.get("created_at") or "",
                "screenshot": action.get("screenshot") or "",
            }
        )
    if steps:
        last = steps[-1]
        target = str(last.get("target") or "")
        if target.startswith(("http://", "https://")):
            last["verification"] = {"kind": "target_contains", "value": target}
        else:
            last["verification"] = {"kind": "completed", "value": ""}
    preconditions = []
    if any(step["kind"] == "desktop" for step in steps):
        preconditions.append("Desktop session available")
    if any(step["kind"] == "browser" for step in steps):
        preconditions.append("Agent browser profile available")
    return {
        "title": session.get("title") or (steps[0]["target"] if steps else "Taught workflow"),
        "agent_id": session.get("agent_id"),
        "steps": steps,
        "variables": variables,
        "preconditions": preconditions,
        "verification": steps[-1] if steps else {},
        "version": 1,
        "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }


def stop_recording(session_id: str) -> dict[str, Any]:
    session = teach_store.require_session(session_id)
    draft = build_draft(session)
    updated = teach_store.update_session(
        session_id,
        status="draft",
        draft=draft,
        title=str(session.get("title") or draft["title"]),
    )
    _publish(ev.WORK_CHANGED, {"scope": "teach", "id": session_id, "status": "draft"})
    return updated


def update_draft(session_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    session = teach_store.require_session(session_id)
    draft = dict(session.get("draft") or {})
    draft.update(dict(payload))
    updated = teach_store.update_session(session_id, draft=draft, status="draft")
    _publish(ev.WORK_CHANGED, {"scope": "teach", "id": session_id, "status": "draft"})
    return updated


def dry_run(session_id: str) -> dict[str, Any]:
    session = teach_store.require_session(session_id)
    agent = agent_service.get_agent(str(session["agent_id"]))
    draft = session.get("draft") or build_draft(session)
    steps = draft.get("steps") or []
    results: list[dict[str, Any]] = []
    for index, step in enumerate(steps):
        permissions, requires_approval = _permissions(
            str(step.get("tool") or ""), str(step.get("action") or "")
        )
        decision = evaluate_action(
            permissions=permissions,
            requires_approval=requires_approval,
            rules=policy_service.rules_for_agent(agent),
            autonomy=str(agent.policy.autonomy or "ask"),
            tool_name=str(step.get("tool") or "desk"),
            args=dict(step.get("args") or {}),
            workspace=workspace_root(agent),
        )
        results.append(
            {
                "index": index,
                "step_id": step.get("id"),
                "tool": step.get("tool"),
                "action": step.get("action"),
                "target": step.get("target"),
                "decision": decision.decision.value,
                "reason": decision.reason,
                "hard_block": decision.hard_block,
                "allowed": decision.allowed,
            }
        )
    return {
        "session_id": session_id,
        "title": draft.get("title"),
        "steps": results,
        "ready": not any(item["decision"] == "block" for item in results),
        "needs_approval": any(item["decision"] == "ask" for item in results),
        "blocked_at": next(
            (item["index"] for item in results if item["decision"] == "block"), None
        ),
    }


def _slug(value: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return text[:48] or "workflow"


def _skill_instructions(draft: dict[str, Any]) -> str:
    lines = [f"# {draft.get('title') or 'Taught workflow'}", ""]
    preconditions = draft.get("preconditions") or []
    if preconditions:
        lines.append("## Preconditions")
        lines.extend(f"- {item}" for item in preconditions)
        lines.append("")
    lines.append("## Steps")
    for index, step in enumerate(draft.get("steps") or [], start=1):
        target = f" `{step.get('target')}`" if step.get("target") else ""
        value = f" with `{step.get('value')}`" if step.get("value") else ""
        lines.append(f"{index}. `{step.get('tool')}` {step.get('action')}{target}{value}")
    variables = draft.get("variables") or {}
    if variables:
        lines.extend(["", "## Variables"])
        lines.extend(
            f"- `{{{name}}}` — {info.get('type', 'text')}"
            for name, info in variables.items()
        )
    verification = draft.get("verification") or {}
    if verification:
        lines.extend(
            [
                "",
                "## Verification",
                f"- {verification.get('kind', 'completed')}: `{verification.get('value', '')}`",
            ]
        )
    lines.append("")
    lines.append("Replay through the agent's policy gate; pause on any mismatch.")
    return "\n".join(lines)


def save_skill(session_id: str) -> dict[str, Any]:
    from palimind.agents import skills as skills_store

    session = teach_store.require_session(session_id)
    draft = session.get("draft") or build_draft(session)
    base = f"taught-{_slug(str(draft.get('title') or session.get('title')))}"
    skill_id = base
    for suffix in range(2, 20):
        if skills_store.get_skill(skill_id) is None:
            break
        skill_id = f"{base}-v{suffix}"
    data = {
        "id": skill_id,
        "name": str(draft.get("title") or session.get("title") or "Taught workflow")[:120],
        "description": f"Taught workflow with {len(draft.get('steps') or [])} step(s).",
        "category": "taught",
        "instructions": _skill_instructions(draft),
        "version": "1",
        "tags": ["taught"],
        "tools": [],
        "source": "user",
    }
    saved = skills_store.install_skill(data)
    updated = teach_store.update_session(session_id, status="saved", skill_id=skill_id)
    _publish(
        ev.WORK_CHANGED,
        {"scope": "teach", "id": session_id, "status": "saved", "skill_id": skill_id},
    )
    return {"skill": saved, "session": updated}


async def _default_driver(step: dict[str, Any], agent: Agent) -> dict[str, Any]:
    from palimind.agents.tools import get_tool
    from palimind.agents.tools.base import ToolContext

    tool = get_tool(str(step.get("tool") or ""))
    if tool is None:
        return {"ok": False, "output": "", "error": f"unknown tool {step.get('tool')}"}
    args = dict(step.get("args") or {})
    ctx = ToolContext(workspace_root=workspace_root(agent))
    result = await tool.run(ctx, **args)
    return {
        "ok": bool(getattr(result, "ok", False)),
        "output": str(getattr(result, "output", "") or ""),
        "error": str(getattr(result, "error", "") or ""),
    }


async def replay(
    session_id: str,
    *,
    driver: Callable[[dict[str, Any], Agent], Any] | None = None,
    dry_run_only: bool = False,
) -> dict[str, Any]:
    session = teach_store.require_session(session_id)
    agent = agent_service.get_agent(str(session["agent_id"]))
    draft = session.get("draft") or build_draft(session)
    results: list[dict[str, Any]] = []
    for index, step in enumerate(draft.get("steps") or []):
        permissions, requires_approval = _permissions(
            str(step.get("tool") or ""), str(step.get("action") or "")
        )
        decision = evaluate_action(
            permissions=permissions,
            requires_approval=requires_approval,
            rules=policy_service.rules_for_agent(agent),
            autonomy=str(agent.policy.autonomy or "ask"),
            tool_name=str(step.get("tool") or "desk"),
            args=dict(step.get("args") or {}),
            workspace=workspace_root(agent),
        )
        if decision.decision.value == "block":
            return {
                "session_id": session_id,
                "status": "blocked",
                "results": results
                + [
                    {
                        "index": index,
                        "step_id": step.get("id"),
                        "status": "blocked",
                        "reason": decision.reason,
                    }
                ],
            }
        if decision.decision.value == "ask" and not dry_run_only:
            return {
                "session_id": session_id,
                "status": "paused",
                "pending_step": index,
                "reason": decision.reason,
                "results": results
                + [
                    {
                        "index": index,
                        "step_id": step.get("id"),
                        "status": "awaiting_approval",
                        "reason": decision.reason,
                    }
                ],
            }
        if dry_run_only:
            results.append(
                {"index": index, "step_id": step.get("id"), "status": "planned"}
            )
            continue
        try:
            outcome = (
                await driver(step, agent)
                if driver is not None
                else await _default_driver(step, agent)
            )
        except Exception as exc:  # noqa: BLE001
            outcome = {"ok": False, "output": "", "error": str(exc)}
        verification = step.get("verification") or {}
        expected = str(verification.get("value") or "")
        output = str(outcome.get("output") or "")
        if outcome.get("ok") and expected and verification.get("kind") in (
            "url_contains",
            "target_contains",
        ):
            if expected not in output:
                return {
                    "session_id": session_id,
                    "status": "paused",
                    "pending_step": index,
                    "reason": f"expected {expected!r} in the result",
                    "results": results
                    + [
                        {
                            "index": index,
                            "step_id": step.get("id"),
                            "status": "mismatch",
                            "reason": "verification failed",
                            "output": output[:500],
                        }
                    ],
                }
        results.append(
            {
                "index": index,
                "step_id": step.get("id"),
                "status": "ok" if outcome.get("ok") else "error",
                "output": output[:500],
                "error": str(outcome.get("error") or "")[:500],
            }
        )
        if not outcome.get("ok"):
            return {"session_id": session_id, "status": "failed", "results": results}
    return {"session_id": session_id, "status": "completed", "results": results}


def reset_for_tests() -> None:
    return None


__all__ = [
    "build_draft",
    "dry_run",
    "get_session",
    "list_sessions",
    "replay",
    "save_skill",
    "start_recording",
    "stop_recording",
    "update_draft",
]
