"""Full legacy import for the Agent OS cutover.

Migrates agent definitions, chats, runs, goals, tasks, queue items, routines,
teams, channels, messages and memory.  A dry run is the default and writes
nothing.  A real run takes a consistent SQLite backup first and restores it if
anything fails.

Idempotency is tracked in ``agent_os_imports`` so the importer can be re-run
after a partial failure without duplicating data.
"""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.models import (
    AgentStatus,
    Goal,
    GoalStatus,
    MemoryScope,
    MemoryType,
    Message,
    RunStatus,
    TaskOrigin,
    TaskStatus,
    ThreadKind,
    utc_now,
)
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import groups as group_store
from palimind.agent_os.store import imports as import_store
from palimind.agent_os.store import memory as memory_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import schema as schema_store
from palimind.agent_os.store import threads as thread_store
from palimind.agent_os.store import work as work_store
from palimind.storage import state_store


class MigrationError(RuntimeError):
    def __init__(self, message: str, *, report: dict[str, Any] | None = None):
        super().__init__(message)
        self.report = report or {}


def _iso(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(float(ts), UTC).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError, OSError):
        return utc_now()


def _loads(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    try:
        parsed = json.loads(str(value or "{}"))
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _legacy_avatar(definition: Any) -> dict[str, Any]:
    """Keep an imported agent's plush-bot look instead of resetting to default."""
    kind = "upload" if str(getattr(definition, "avatar_type", "") or "") == "upload" else "bot"
    config = getattr(definition, "avatar_config", None)
    if not isinstance(config, dict):
        config = {}
    return {
        "kind": kind,
        "type": kind,
        "config": dict(config),
        "upload": str(getattr(definition, "avatar_upload", "") or ""),
    }


def _mapping(definition: Any) -> dict[str, Any]:
    display_name = (
        str(getattr(definition, "display_name", "") or "")
        or str(getattr(definition, "title", "") or "")
        or str(getattr(definition, "name", "") or "")
    )
    role = str(getattr(definition, "title", "") or "").strip()
    description = str(getattr(definition, "description", "") or "").strip()
    instructions = str(
        getattr(definition, "custom_instructions", "")
        or getattr(definition, "system_prompt", "")
        or ""
    ).strip()
    pack = str(getattr(definition, "tool_pack", "") or "auto").strip() or "auto"
    provider = str(getattr(definition, "provider", "") or "ollama").strip() or "ollama"
    status = AgentStatus.DISABLED if not bool(getattr(definition, "enabled", True)) else AgentStatus.IDLE
    return {
        "name": str(getattr(definition, "name", "") or ""),
        "display_name": display_name,
        "role": role,
        "description": description,
        "avatar": _legacy_avatar(definition),
        "charter": {
            "instructions": instructions,
            "personality": str(getattr(definition, "personality_style", "") or ""),
            "success_criteria": str(getattr(definition, "success_criteria", "") or ""),
        },
        "model": {
            "provider": provider,
            "model": str(getattr(definition, "model", "") or ""),
            "effort": str(getattr(definition, "reasoning_effort", "") or "auto"),
        },
        "capabilities": {
            "tool_packs": [pack],
            "tools": list(getattr(definition, "tools", []) or []),
            "skills": list(getattr(definition, "skills", []) or []),
            "mcp_servers": [],
            "knowledge_scope": dict(getattr(definition, "knowledge_scope", {}) or {}),
            "desk_profile": str(getattr(definition, "browser_profile", "") or "shared"),
        },
        "policy": {
            "autonomy": str(getattr(definition, "autonomy_level", "") or "ask"),
            "rules": [],
            "budgets": {},
            "quiet_hours": {},
            "max_concurrent": int(getattr(definition, "max_concurrent_runs", 1) or 1),
        },
        "workspace": {
            "dir": str(getattr(definition, "workspace_dir", "") or ""),
            "project_id": "",
        },
        "status": status.value,
        "archived_at": str(getattr(definition, "hidden_at", "") or "") or None,
        "memory_scope": str(getattr(definition, "memory_mode", "") or "agent"),
    }


def legacy_agents() -> list[Any]:
    try:
        from palimind.agents.registry import get_registry

        return list(get_registry().all())
    except Exception:  # noqa: BLE001 - absence of legacy data is normal
        return []


def _rows(sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    conn = state_store.state_connection()
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()


def _backup_state_db() -> Path | None:
    db = state_store.state_db_path()
    if not db.exists():
        return None
    folder = db.parent / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"state-pre-agents-v2-{int(time.time())}.db"
    src = sqlite3.connect(str(db))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return target


def _restore_state_db(backup: Path) -> None:
    db = state_store.state_db_path()
    src = sqlite3.connect(str(backup))
    dst = sqlite3.connect(str(db))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    state_store._initialised.discard(str(db))
    schema_store.reset_for_tests()


def _counts() -> dict[str, int]:
    conn = schema_store.ensure_schema()
    tables = {
        "agents": "agent_os_agents",
        "threads": "agent_os_threads",
        "messages": "agent_os_messages",
        "runs": "agent_os_runs",
        "goals": "agent_os_goals",
        "tasks": "agent_os_tasks",
        "triggers": "agent_os_triggers",
        "groups": "agent_os_groups",
        "memory": "agent_os_memory",
    }
    out: dict[str, int] = {}
    try:
        for key, table in tables.items():
            row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
            out[key] = int(row[0]) if row else 0
    finally:
        conn.close()
    return out


def _should_skip(source: str, key: str, dry_run: bool) -> bool:
    return not dry_run and import_store.is_imported(source, key)


def _mark(source: str, key: str, target_id: str, dry_run: bool) -> None:
    if not dry_run:
        import_store.mark_imported(source, key, target_id)


def _import_agents(
    definitions: list[Any], *, dry_run: bool, update_existing: bool
) -> tuple[dict[str, str], dict[str, int], list[dict[str, Any]]]:
    mapping: dict[str, str] = {}
    counts = {"created": 0, "updated": 0, "skipped": 0}
    report: list[dict[str, Any]] = []
    for definition in definitions:
        payload = _mapping(definition)
        legacy_id = str(getattr(definition, "id", "") or "")
        name = str(payload.get("name") or "").strip()
        if not name:
            counts["skipped"] += 1
            report.append({"name": "", "action": "skipped", "reason": "missing name"})
            continue
        existing = agent_store.get_agent_by_name(name)
        if existing is not None:
            mapping[legacy_id] = existing.id
            if update_existing:
                if not dry_run:
                    agent_service.update_agent(existing.id, payload)
                counts["updated"] += 1
                report.append({"name": name, "action": "updated", "id": existing.id})
            else:
                counts["skipped"] += 1
                report.append({"name": name, "action": "skipped", "reason": "already imported"})
            continue
        if dry_run:
            mapping[legacy_id] = f"dry:{legacy_id}"
            counts["created"] += 1
            report.append({"name": name, "action": "would_create"})
            continue
        created = agent_service.create_agent(payload)
        if payload.get("archived_at"):
            created.archived_at = payload["archived_at"]
            agent_store.update_agent(created)
        mapping[legacy_id] = created.id
        _mark("agent", legacy_id, created.id, dry_run)
        counts["created"] += 1
        report.append({"name": name, "action": "created", "id": created.id})
    return mapping, counts, report


def _v2_agent(mapping: dict[str, str], legacy_id: str) -> str:
    return mapping.get(str(legacy_id), "")


def _import_chats(mapping: dict[str, str], *, dry_run: bool) -> int:
    rows = _rows("SELECT agent_id, seq, role, content, timestamp FROM agent_chat ORDER BY agent_id, seq")
    grouped: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        grouped.setdefault(str(row["agent_id"]), []).append(row)
    imported = 0
    for legacy_agent_id, items in grouped.items():
        key = f"chat:{legacy_agent_id}"
        if _should_skip("chat", key, dry_run):
            continue
        agent_id = _v2_agent(mapping, legacy_agent_id)
        if not agent_id:
            continue
        if dry_run or agent_id.startswith("dry:"):
            imported += len(items)
            continue
        threads = thread_store.list_threads(agent_id, limit=100)
        thread = next((item for item in threads if item.title == "[legacy] chat"), None)
        if thread is None:
            thread = thread_store.create_thread(agent_id, title="[legacy] chat", kind=ThreadKind.CHAT)
        existing = thread_store.count_messages(thread.id)
        if existing == 0:
            for row in items:
                role = str(row["role"] or "user")
                author_kind = "user" if role == "user" else ("system" if role == "system" else "agent")
                thread_store.append_message(
                    Message(
                        id=ids.message_id(),
                        thread_id=thread.id,
                        author_kind=author_kind,
                        author_id="user" if author_kind == "user" else agent_id,
                        role=role,
                        content=str(row["content"] or ""),
                        created_at=_iso(row["timestamp"]),
                    )
                )
                imported += 1
        _mark("chat", key, thread.id, dry_run)
    return imported


def _import_runs(mapping: dict[str, str], *, dry_run: bool) -> int:
    rows = _rows("SELECT agent_id, run_id, value, timestamp, status FROM runs ORDER BY timestamp ASC")
    imported = 0
    for row in rows:
        key = f"run:{row['agent_id']}:{row['run_id']}"
        if _should_skip("run", key, dry_run):
            continue
        agent_id = _v2_agent(mapping, str(row["agent_id"]))
        if not agent_id:
            continue
        if dry_run or agent_id.startswith("dry:"):
            imported += 1
            continue
        value = _loads(row["value"])
        legacy_status = str(value.get("status") or row["status"] or "").lower()
        status = {
            "completed": RunStatus.COMPLETED,
            "success": RunStatus.COMPLETED,
            "done": RunStatus.COMPLETED,
            "failed": RunStatus.FAILED,
            "error": RunStatus.FAILED,
            "cancelled": RunStatus.CANCELLED,
            "stopped": RunStatus.CANCELLED,
        }.get(legacy_status, RunStatus.COMPLETED if value.get("output") else RunStatus.FAILED)
        run = run_store.create_run(
            agent_id,
            input=str(value.get("input") or ""),
            provider=str(value.get("provider") or ""),
            model=str(value.get("model") or ""),
        )
        run.status = status
        run.output = str(value.get("output") or "")
        run.error = str(value.get("error") or "")
        run.usage = _loads(value.get("usage")) if value.get("usage") else {}
        run.artifacts = list(value.get("artifacts") or [])
        run.trace = [
            {"type": "legacy.run", "legacy_run_id": str(row["run_id"]), "ts": row["timestamp"]}
        ]
        run.created_at = _iso(row["timestamp"])
        run.started_at = _iso(row["timestamp"])
        run.finished_at = _iso(row["timestamp"])
        run.updated_at = run.finished_at
        run_store.update_run(run)
        _mark("run", key, run.id, dry_run)
        imported += 1
    return imported


def _import_goals(mapping: dict[str, str], *, dry_run: bool) -> int:
    try:
        from palimind.agents.goals import list_goals
    except Exception:  # noqa: BLE001
        return 0
    imported = 0
    for index, item in enumerate(list_goals()):
        key = f"goal:{item.get('id') or index}"
        if _should_skip("goal", key, dry_run):
            continue
        agent_id = _v2_agent(mapping, str(item.get("agent_id") or ""))
        if not agent_id:
            continue
        if dry_run or agent_id.startswith("dry:"):
            imported += 1
            continue
        raw_status = str(item.get("status") or "active").lower()
        status = {
            "active": GoalStatus.ACTIVE,
            "paused": GoalStatus.PAUSED,
            "completed": GoalStatus.COMPLETED,
            "failed": GoalStatus.FAILED,
        }.get(raw_status, GoalStatus.ACTIVE)
        title = str(item.get("title") or item.get("name") or item.get("objective") or "Imported goal")
        goal = Goal(
            id=ids.goal_id(),
            agent_id=agent_id,
            title=title[:200],
            intent=str(item.get("objective") or item.get("prompt") or ""),
            success_criteria=str(item.get("success_criteria") or ""),
            status=status,
            created_at=_iso(item.get("created_at") or item.get("timestamp") or time.time()),
        )
        work_store.create_goal(goal)
        _mark("goal", key, goal.id, dry_run)
        imported += 1
    return imported


def _task_status(raw: str) -> TaskStatus:
    return {
        "open": TaskStatus.QUEUED,
        "running": TaskStatus.COMPLETED,
        "waiting": TaskStatus.WAITING,
        "closed": TaskStatus.COMPLETED,
        "completed": TaskStatus.COMPLETED,
        "done": TaskStatus.COMPLETED,
        "failed": TaskStatus.FAILED,
        "cancelled": TaskStatus.CANCELLED,
        "queued": TaskStatus.QUEUED,
        "review": TaskStatus.REVIEW,
    }.get(str(raw or "open").lower(), TaskStatus.QUEUED)


def _import_tasks(mapping: dict[str, str], *, dry_run: bool) -> int:
    try:
        from palimind.agents.tasks import list_tasks
    except Exception:  # noqa: BLE001
        return 0
    imported = 0
    for item in list_tasks(include_closed=True, limit=500):
        key = f"task:{item.get('id')}"
        if _should_skip("task", key, dry_run):
            continue
        agent_id = _v2_agent(mapping, str(item.get("agent_id") or ""))
        if not agent_id:
            continue
        if dry_run or agent_id.startswith("dry:"):
            imported += 1
            continue
        title = str(item.get("title") or item.get("input") or item.get("brief") or "Imported task")
        task = work_store.new_task(
            agent_id,
            title=title[:160],
            brief=str(item.get("input") or item.get("brief") or ""),
            origin=TaskOrigin.USER,
            priority=int(item.get("priority") or 0),
        )
        task.status = _task_status(str(item.get("status") or ""))
        task.created_at = _iso(item.get("created_at") or time.time())
        task.updated_at = _iso(item.get("updated_at") or item.get("created_at") or time.time())
        work_store.create_task(task)
        _mark("task", key, task.id, dry_run)
        imported += 1
    for row in _rows("SELECT * FROM queue_items ORDER BY created_at ASC"):
        key = f"queue:{row['id']}"
        if _should_skip("queue", key, dry_run):
            continue
        value = _loads(row["value"])
        if str(row["target_type"]) != "task":
            continue
        agent_id = _v2_agent(mapping, str(value.get("agent_id") or ""))
        if not agent_id:
            continue
        if dry_run or agent_id.startswith("dry:"):
            imported += 1
            continue
        task = work_store.new_task(
            agent_id,
            title=str(value.get("input") or value.get("text") or "Queued work")[:160],
            brief=str(value.get("input") or value.get("text") or ""),
            origin=TaskOrigin.USER,
        )
        task.status = TaskStatus.QUEUED
        task.created_at = _iso(row["created_at"])
        task.updated_at = task.created_at
        work_store.create_task(task)
        _mark("queue", key, task.id, dry_run)
        imported += 1
    return imported


def _import_groups(mapping: dict[str, str], *, dry_run: bool) -> tuple[int, dict[str, str], dict[str, str]]:
    imported = 0
    team_map: dict[str, str] = {}
    channel_map: dict[str, str] = {}
    try:
        teams = state_store.list_team_records()
    except Exception:  # noqa: BLE001
        teams = []
    for team in teams:
        legacy_id = str(team.get("id") or "")
        key = f"team:{legacy_id}"
        if _should_skip("team", key, dry_run):
            team_map[legacy_id] = ""
            continue
        member_ids = [
            _v2_agent(mapping, str(item.get("agent_id") or item.get("id") or ""))
            for item in (team.get("members") or [])
        ]
        member_ids = [item for item in member_ids if item and not item.startswith("dry:")]
        lead = _v2_agent(mapping, str(team.get("manager_agent_id") or ""))
        if lead and lead not in member_ids:
            member_ids.insert(0, lead)
        group = group_store.new_group(
            kind="team",
            name=str(team.get("name") or "Imported team"),
            purpose=str(team.get("purpose") or team.get("description") or ""),
            lead_agent_id=lead or (member_ids[0] if member_ids else ""),
            members=[
                {"agent_id": agent_id, "role": "lead" if agent_id == (lead or member_ids[0]) else "member"}
                for agent_id in member_ids
            ],
        )
        if not dry_run:
            group_store.create_group(group)
        team_map[legacy_id] = "" if dry_run else group.id
        _mark("team", key, group.id, dry_run)
        imported += 1
        for row in _rows(
            "SELECT * FROM team_messages WHERE team_id = ? ORDER BY seq", (legacy_id,)
        ):
            value = _loads(row["value"])
            if dry_run or not member_ids:
                continue
            try:
                thread = group_store.ensure_group_thread(group_store.require_group(group.id))
                sender = _v2_agent(mapping, str(value.get("sender_id") or value.get("agent_id") or ""))
                thread_store.append_message(
                    Message(
                        id=ids.message_id(),
                        thread_id=thread.id,
                        author_kind="agent" if sender else "user",
                        author_id=sender or "user",
                        role="assistant" if sender else "user",
                        content=str(value.get("content") or value.get("text") or ""),
                        created_at=_iso(row["timestamp"]),
                    )
                )
            except Exception:  # noqa: BLE001
                continue
    for row in _rows("SELECT * FROM channels ORDER BY created_at ASC"):
        legacy_id = str(row["id"])
        key = f"channel:{legacy_id}"
        if _should_skip("channel", key, dry_run):
            channel_map[legacy_id] = ""
            continue
        member_rows = _rows(
            "SELECT agent_id, role FROM channel_members WHERE channel_id = ?", (legacy_id,)
        )
        member_ids = [
            _v2_agent(mapping, str(item["agent_id"]))
            for item in member_rows
        ]
        member_ids = [item for item in member_ids if item and not item.startswith("dry:")]
        lead = _v2_agent(mapping, str(row["lead_agent_id"] or ""))
        group = group_store.new_group(
            kind="channel",
            name=str(row["name"] or "Imported channel"),
            purpose=str(row["purpose"] or ""),
            lead_agent_id=lead or (member_ids[0] if member_ids else ""),
            members=[
                {"agent_id": agent_id, "role": "lead" if agent_id == (lead or member_ids[0]) else "member"}
                for agent_id in member_ids
            ],
        )
        if not dry_run:
            group_store.create_group(group)
        channel_map[legacy_id] = "" if dry_run else group.id
        _mark("channel", key, group.id, dry_run)
        imported += 1
        for message_row in _rows(
            "SELECT * FROM channel_messages WHERE channel_id = ? ORDER BY seq", (legacy_id,)
        ):
            value = _loads(message_row["value"])
            if dry_run or not member_ids:
                continue
            try:
                thread = group_store.ensure_group_thread(group_store.require_group(group.id))
                sender = _v2_agent(mapping, str(value.get("author_id") or value.get("agent_id") or ""))
                thread_store.append_message(
                    Message(
                        id=ids.message_id(),
                        thread_id=thread.id,
                        author_kind="agent" if sender else "user",
                        author_id=sender or "user",
                        role="assistant" if sender else "user",
                        content=str(value.get("text") or value.get("content") or ""),
                        created_at=_iso(message_row["created_at"]),
                    )
                )
            except Exception:  # noqa: BLE001
                continue
    return imported, team_map, channel_map


def _import_routines(
    mapping: dict[str, str],
    team_map: dict[str, str],
    channel_map: dict[str, str],
    *,
    dry_run: bool,
) -> int:
    from palimind.agent_os.services import triggers as trigger_service

    imported = 0
    for row in _rows("SELECT * FROM routines ORDER BY updated_at ASC"):
        key = f"routine:{row['id']}"
        if _should_skip("routine", key, dry_run):
            continue
        value = _loads(row["value"])
        target_type = str(value.get("target_type") or "agent")
        target_id = str(value.get("target_id") or "")
        agent_id = ""
        group_id = ""
        if target_type == "agent":
            agent_id = _v2_agent(mapping, target_id)
        elif target_type == "team":
            group_id = team_map.get(target_id, "")
            if group_id:
                group = group_store.get_group(group_id)
                agent_id = group.lead_agent_id if group is not None else ""
        elif target_type == "channel":
            group_id = channel_map.get(target_id, "")
            if group_id:
                group = group_store.get_group(group_id)
                agent_id = group.lead_agent_id if group is not None else ""
        if not agent_id:
            continue
        if dry_run or agent_id.startswith("dry:"):
            imported += 1
            continue
        run_mode = str(value.get("run_mode") or value.get("mode") or "manual").lower()
        if run_mode == "scheduled":
            kind = "schedule"
        elif run_mode == "watcher":
            kind = "watcher"
        else:
            kind = "manual"
        schedule = str(value.get("schedule") or "")
        if kind == "schedule" and not schedule:
            continue
        payload = {
            "kind": kind,
            "schedule": schedule,
            "template": str(value.get("prompt") or value.get("input") or value.get("title") or ""),
            "enabled": bool(row["enabled"]),
            "filter": {
                "auto_run": True,
                "group_id": group_id,
                "path": value.get("watcher_pattern") or "",
            },
            "missed_run_policy": "skip",
        }
        if dry_run:
            imported += 1
            continue
        try:
            trigger = trigger_service.create_trigger(agent_id, payload)
        except Exception:  # noqa: BLE001
            continue
        _mark("routine", key, trigger["id"], dry_run)
        imported += 1
    return imported


def _import_memory(mapping: dict[str, str], *, dry_run: bool) -> int:
    try:
        from palimind.agents.memory import read_memory
    except Exception:  # noqa: BLE001
        return 0
    imported = 0
    for legacy_id, agent_id in mapping.items():
        if not agent_id:
            continue
        try:
            entries = read_memory(legacy_id)
        except Exception:  # noqa: BLE001
            entries = []
        if dry_run or agent_id.startswith("dry:"):
            imported += sum(1 for entry in entries if str(entry.get("content") or "").strip())
            continue
        for entry in entries:
            content = str(entry.get("content") or "").strip()
            if not content:
                continue
            key = f"memory:{legacy_id}:{entry.get('id') or content[:32]}"
            if _should_skip("memory", key, dry_run):
                continue
            if dry_run:
                imported += 1
                continue
            item = memory_store.create_memory(
                agent_id,
                content,
                scope=MemoryScope.AGENT,
                type=str(entry.get("type") or MemoryType.FACT.value),
                source="legacy",
                confidence=float(entry.get("confidence") or 0.8),
                status="confirmed",
            )
            _mark("memory", key, item.id, dry_run)
            imported += 1
    return imported


def _report_base(dry_run: bool) -> dict[str, Any]:
    return {
        "dry_run": dry_run,
        "started_at": utc_now(),
        "counts": {},
        "agents": [],
        "errors": [],
    }


def import_legacy(
    *,
    dry_run: bool = True,
    update_existing: bool = False,
) -> dict[str, Any]:
    definitions = legacy_agents()
    report = _report_base(dry_run)
    backup: Path | None = None
    if not dry_run:
        backup = _backup_state_db()
        report["backup"] = str(backup) if backup else ""
    try:
        mapping, agent_counts, agent_report = _import_agents(
            definitions, dry_run=dry_run, update_existing=update_existing
        )
        report["agents"] = agent_report
        report["counts"].update({f"agents_{key}": value for key, value in agent_counts.items()})
        report["counts"]["chats"] = _import_chats(mapping, dry_run=dry_run)
        report["counts"]["runs"] = _import_runs(mapping, dry_run=dry_run)
        report["counts"]["goals"] = _import_goals(mapping, dry_run=dry_run)
        report["counts"]["tasks"] = _import_tasks(mapping, dry_run=dry_run)
        groups, team_map, channel_map = _import_groups(mapping, dry_run=dry_run)
        report["counts"]["groups"] = groups
        report["counts"]["routines"] = _import_routines(
            mapping, team_map, channel_map, dry_run=dry_run
        )
        report["counts"]["memory"] = _import_memory(mapping, dry_run=dry_run)
        report["counts"]["existing"] = _counts()
        report["finished_at"] = utc_now()
        report["ok"] = True
        return report
    except Exception as exc:  # noqa: BLE001
        report["ok"] = False
        report["errors"].append(str(exc))
        if backup is not None:
            try:
                _restore_state_db(backup)
                report["rolled_back"] = True
            except Exception as restore_exc:  # noqa: BLE001
                report["rolled_back"] = False
                report["errors"].append(f"rollback failed: {restore_exc}")
        raise MigrationError(str(exc), report=report) from exc


__all__ = ["MigrationError", "import_legacy", "legacy_agents"]
