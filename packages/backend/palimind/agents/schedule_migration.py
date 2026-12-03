"""One-time migration from per-agent schedules to routines.

Agents used to carry one cron schedule (and one watcher pattern) in their
definition. Routines support multiple schedules, teams, run history and
watchers. We create a routine for each legacy schedule, record its id on the
agent, and let the scheduler skip the legacy path from then on.
"""

from __future__ import annotations

from datetime import UTC, datetime

_MIGRATION_DONE = False


def migrate_agent_schedules() -> int:
    global _MIGRATION_DONE
    if _MIGRATION_DONE:
        return 0
    _MIGRATION_DONE = True

    from palimind.agents import routines
    from palimind.agents.registry import get_registry

    registry = get_registry()
    created = 0
    for defn in registry.all():
        if getattr(defn, "schedule_routine_id", ""):
            continue
        if getattr(defn, "run_mode", "") not in ("scheduled", "watcher"):
            continue
        schedule = getattr(defn, "schedule", None)
        pattern = getattr(defn, "watcher_pattern", None)
        if defn.run_mode == "scheduled" and not schedule:
            continue
        if defn.run_mode == "watcher" and not pattern:
            continue
        label = getattr(defn, "label", "") or getattr(defn, "name", "Agent")
        input_text = (
            str(getattr(defn, "goal", "") or "").strip()
            or str(getattr(defn, "success_criteria", "") or "").strip()
            or "Execute your scheduled task now."
        )
        routine_name = f"{label} schedule"
        existing = next(
            (
                item
                for item in routines.list_routines(limit=1000)
                if item.get("target_type") == "agent"
                and str(item.get("target_id")) == defn.id
                and str(item.get("name")) == routine_name
            ),
            None,
        )
        if existing is not None:
            try:
                registry.update(
                    defn.id,
                    {
                        "schedule_routine_id": str(existing.get("id") or ""),
                        "schedule_migrated_at": datetime.now(UTC).isoformat(),
                    },
                )
            except Exception:
                pass
            continue
        try:
            routine = routines.create_routine(
                {
                    "name": f"{label} schedule",
                    "target_type": "agent",
                    "target_id": defn.id,
                    "input": input_text,
                    "run_mode": defn.run_mode,
                    "schedule": schedule,
                    "watcher_pattern": pattern,
                    "tool_pack": getattr(defn, "tool_pack", "auto"),
                    "working_root": getattr(defn, "workspace_dir", ""),
                    "session_mode": "routine",
                    "enabled": True,
                }
            )
        except Exception as exc:  # noqa: BLE001 - a bad routine must not stop startup
            print(f"[agents] schedule migration failed for {defn.id}: {exc}")
            continue
        try:
            registry.update(
                defn.id,
                {
                    "schedule_routine_id": str(routine.get("id") or ""),
                    "schedule_migrated_at": datetime.now(UTC).isoformat(),
                },
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[agents] could not mark {defn.id} as schedule-migrated: {exc}")
            continue
        created += 1
    return created
