"""Versioned agent import/export and templates for Agent OS v2.

The archive is a small zip with one ``palimind-import.json`` manifest.  Every
profile is staged and validated before any agent is created; secrets and local
account references are stripped on export and on import.  A failed import
rolls back everything it created.
"""

from __future__ import annotations

import io
import json
import time
import uuid
import zipfile
from typing import Any

FORMAT = "palimind-agent-archive"
TEMPLATE_FORMAT = "palimind-agent-template"
VERSION = 1
MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_ENTRIES = 100
MAX_MANIFEST_BYTES = 10 * 1024 * 1024

_SECRET_KEYS = {
    "api_key",
    "apikey",
    "api-key",
    "token",
    "access_token",
    "refresh_token",
    "password",
    "passwd",
    "secret",
    "client_secret",
    "credential",
    "credentials",
    "private_key",
    "webhook_secret",
    "authorization",
    "cookie",
    "account_id",
    "remote_roles",
}


class ArchiveError(ValueError):
    pass


def _strip(value: Any, *, depth: int = 0) -> Any:
    if depth > 8:
        return None
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key).lower()
            if name in _SECRET_KEYS or name.endswith("_token"):
                continue
            out[key] = _strip(item, depth=depth + 1)
        return out
    if isinstance(value, list):
        return [_strip(item, depth=depth + 1) for item in value[:200]]
    if isinstance(value, str):
        return value[:20_000]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:2000]


def _profile(agent: Any) -> dict[str, Any]:
    data = agent.to_dict()
    return _strip(
        {
            "name": data.get("name"),
            "display_name": data.get("display_name"),
            "role": data.get("role"),
            "description": data.get("description"),
            "avatar": data.get("avatar"),
            "charter": data.get("charter"),
            "model": data.get("model"),
            "capabilities": data.get("capabilities"),
            "policy": data.get("policy"),
            "workspace": {"project_id": (data.get("workspace") or {}).get("project_id", "")},
            "memory_scope": data.get("memory_scope"),
        }
    )


def _triggers(agent_id: str) -> list[dict[str, Any]]:
    from palimind.agent_os.services import triggers as trigger_service

    out: list[dict[str, Any]] = []
    for item in trigger_service.list_triggers(agent_id):
        out.append(
            _strip(
                {
                    "kind": item.get("kind"),
                    "schedule": item.get("schedule"),
                    "template": item.get("template"),
                    "filter": item.get("filter"),
                    "enabled": item.get("enabled"),
                    "quiet_hours": item.get("quiet_hours"),
                    "missed_run_policy": item.get("missed_run_policy"),
                }
            )
        )
    return out


def _memories(agent_id: str) -> list[dict[str, Any]]:
    from palimind.agent_os.services import memory as memory_service

    return [
        _strip(
            {
                "content": item.get("content"),
                "scope": item.get("scope"),
                "type": item.get("type"),
                "status": item.get("status"),
                "confidence": item.get("confidence"),
            }
        )
        for item in memory_service.list_memory(agent_id, limit=500)
    ]


def export_agents(agent_ids: list[str] | None = None, *, include_memories: bool = True) -> bytes:
    from palimind.agent_os.services import agents as agent_service

    ids = [str(item) for item in (agent_ids or []) if str(item)]
    agents = (
        [agent_service.get_agent(agent_id) for agent_id in ids]
        if ids
        else agent_service.list_agents(include_archived=False)
    )
    manifest = {
        "format": FORMAT,
        "version": VERSION,
        "created_at": time.time(),
        "agents": [
            {
                "profile": _profile(agent),
                "triggers": _triggers(agent.id),
                "memories": _memories(agent.id) if include_memories else [],
            }
            for agent in agents
        ],
    }
    return _zip(manifest)


def export_template(agent_id: str) -> bytes:
    from palimind.agent_os.services import agents as agent_service

    agent = agent_service.get_agent(agent_id)
    manifest = {
        "format": TEMPLATE_FORMAT,
        "version": VERSION,
        "created_at": time.time(),
        "agents": [
            {
                "profile": _profile(agent),
                "triggers": _triggers(agent.id),
                "memories": [],
            }
        ],
    }
    return _zip(manifest)


def _zip(manifest: dict[str, Any]) -> bytes:
    payload = json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    out = io.BytesIO()
    info = zipfile.ZipInfo("palimind-import.json", date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(info, payload)
    return out.getvalue()


def validate_archive(data: bytes, *, template: bool = False) -> dict[str, Any]:
    raw = bytes(data or b"")
    if not raw:
        raise ArchiveError("archive is empty")
    if len(raw) > MAX_ARCHIVE_BYTES:
        raise ArchiveError("archive is too large")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_ENTRIES:
                raise ArchiveError("archive has too many entries")
            for info in infos:
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/"):
                    raise ArchiveError("archive contains an unsafe path")
                if info.file_size > MAX_MANIFEST_BYTES:
                    raise ArchiveError("archive entry is too large")
            names = [item.filename for item in infos]
            if "palimind-import.json" not in names:
                raise ArchiveError("palimind-import.json is missing")
            manifest_raw = archive.read("palimind-import.json")
    except zipfile.BadZipFile as exc:
        raise ArchiveError("archive is not a valid zip") from exc
    try:
        manifest = json.loads(manifest_raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ArchiveError("archive manifest is not valid JSON") from exc
    if not isinstance(manifest, dict):
        raise ArchiveError("archive manifest is malformed")
    expected = TEMPLATE_FORMAT if template else FORMAT
    if manifest.get("format") != expected:
        raise ArchiveError(f"expected a {expected} archive")
    if int(manifest.get("version") or 0) != VERSION:
        raise ArchiveError(f"unsupported archive version: {manifest.get('version')}")
    agents = manifest.get("agents")
    if not isinstance(agents, list) or not agents:
        raise ArchiveError("archive has no agents")
    names: set[str] = set()
    for item in agents:
        profile = item.get("profile") if isinstance(item, dict) else None
        if not isinstance(profile, dict):
            raise ArchiveError("agent profile is missing")
        name = str(profile.get("name") or "").strip()
        if not name:
            raise ArchiveError("agent name is required")
        if name in names:
            raise ArchiveError(f"duplicate agent name in archive: {name}")
        names.add(name)
    return manifest


def _secret_count(value: Any, *, depth: int = 0) -> int:
    if depth > 8:
        return 0
    if isinstance(value, dict):
        total = 0
        for key, item in value.items():
            name = str(key).lower()
            if name in _SECRET_KEYS or name.endswith("_token"):
                total += 1
            else:
                total += _secret_count(item, depth=depth + 1)
        return total
    if isinstance(value, list):
        return sum(_secret_count(item, depth=depth + 1) for item in value[:200])
    return 0


def preview_import(
    data: bytes,
    *,
    conflict: str = "rename",
    template: bool = False,
) -> dict[str, Any]:
    """Validate an archive and show the planned actions without creating agents."""
    from palimind.agent_os.services import agents as agent_service

    manifest = validate_archive(data, template=template)
    conflict = str(conflict or "rename").lower()
    if conflict not in ("rename", "skip", "overwrite"):
        raise ArchiveError("conflict must be rename, skip or overwrite")
    existing = {
        str(item.get("name")): item
        for item in agent_service.list_agents(include_archived=True)
    }
    names = set(existing)
    planned: list[dict[str, Any]] = []
    for item in manifest["agents"]:
        profile = item["profile"]
        name = str(profile.get("name") or "").strip()
        target = name
        action = "created"
        if name in existing:
            if conflict == "skip":
                action = "skipped"
            elif conflict == "rename":
                target = _unique_name(name, names)
                action = "renamed"
            else:
                action = "updated"
        names.add(target)
        planned.append(
            {
                "name": name,
                "target_name": target,
                "id": str(existing[name]["id"]) if conflict == "overwrite" and name in existing else "",
                "action": action,
                "triggers": len(item.get("triggers") or []),
                "memories": len(item.get("memories") or []),
                "secrets_removed": _secret_count(profile)
                + _secret_count(item.get("triggers") or []),
            }
        )
    return {
        "format": manifest.get("format"),
        "version": manifest.get("version"),
        "conflict": conflict,
        "agents": planned,
        "count": len(planned),
        "secrets_removed": sum(item["secrets_removed"] for item in planned),
    }


def _unique_name(name: str, existing: set[str], suffix: str = "copy") -> str:
    candidate = f"{name}-{suffix}"
    index = 2
    while candidate in existing:
        candidate = f"{name}-{suffix}-{index}"
        index += 1
    return candidate


def import_agents(
    data: bytes,
    *,
    conflict: str = "rename",
    template: bool = False,
) -> dict[str, Any]:
    from palimind.agent_os.services import agents as agent_service
    from palimind.agent_os.services import memory as memory_service
    from palimind.agent_os.services import triggers as trigger_service

    manifest = validate_archive(data, template=template)
    conflict = str(conflict or "rename").lower()
    if conflict not in ("rename", "skip", "overwrite"):
        raise ArchiveError("conflict must be rename, skip or overwrite")

    existing = {
        str(item.get("name")): item
        for item in agent_service.list_agents(include_archived=True)
    }
    created_ids: list[str] = []
    created_triggers: list[str] = []
    results: list[dict[str, Any]] = []
    try:
        for item in manifest["agents"]:
            profile = _strip(item["profile"])
            name = str(profile.get("name") or "").strip()
            if name in existing:
                if conflict == "skip":
                    results.append({"name": name, "action": "skipped"})
                    continue
                if conflict == "rename":
                    profile["name"] = _unique_name(name, set(existing))
                else:
                    profile["name"] = name
            if name in existing and conflict == "overwrite":
                agent = agent_service.update_agent(str(existing[name]["id"]), profile)
                action = "updated"
            else:
                agent = agent_service.create_agent(profile)
                created_ids.append(agent.id)
                action = "created"
            existing[agent.name] = agent_service.agent_summary(agent)
            for trigger in item.get("triggers") or []:
                if not isinstance(trigger, dict):
                    continue
                try:
                    created = trigger_service.create_trigger(agent.id, _strip(trigger))
                    created_triggers.append(created["id"])
                except Exception:
                    continue
            for memory in item.get("memories") or []:
                if not isinstance(memory, dict):
                    continue
                try:
                    memory_service.create_memory(agent.id, _strip(memory))
                except Exception:
                    continue
            results.append({"name": agent.name, "id": agent.id, "action": action})
    except Exception as exc:
        for trigger_id in created_triggers:
            try:
                trigger_service.delete_trigger(trigger_id)
            except Exception:
                pass
        for agent_id in created_ids:
            try:
                agent_service.delete_agent(agent_id)
            except Exception:
                pass
        raise ArchiveError(f"import failed and was rolled back: {exc}") from exc
    return {
        "format": manifest.get("format"),
        "version": manifest.get("version"),
        "results": results,
    }


def import_id() -> str:
    return f"import_{uuid.uuid4().hex[:16]}"


__all__ = [
    "ArchiveError",
    "FORMAT",
    "TEMPLATE_FORMAT",
    "VERSION",
    "export_agents",
    "export_template",
    "import_agents",
    "preview_import",
    "validate_archive",
]
