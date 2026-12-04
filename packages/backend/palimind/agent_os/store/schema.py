"""Agent OS storage schema and idempotent migrations.

The v2 work graph lives in the same ``state.db`` as the rest of PaliMind so a
task/run transition and its event write can be atomic.  Tables are prefixed
``agent_os_``; the legacy tables are untouched.

Design rules:

* every migration is idempotent and safe to re-run after a crash;
* WAL and foreign keys are enabled by :mod:`palimind.storage.state_store`;
* no table is dropped by an automatic migration;
* ``agent_os_schema_version`` records the last completed version.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 14

_ready: set[str] = set()

_V1 = """
CREATE TABLE IF NOT EXISTS agent_os_schema_version (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_os_agents (
    id             TEXT PRIMARY KEY,
    name           TEXT NOT NULL UNIQUE,
    display_name   TEXT NOT NULL DEFAULT '',
    role           TEXT NOT NULL DEFAULT '',
    description    TEXT NOT NULL DEFAULT '',
    status         TEXT NOT NULL DEFAULT 'idle',
    config         TEXT NOT NULL DEFAULT '{}',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    archived_at    TEXT,
    schema_version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_agent_os_agents_status
    ON agent_os_agents(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_agent_os_agents_archived
    ON agent_os_agents(archived_at);

CREATE TABLE IF NOT EXISTS agent_os_agent_sections (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_os_goals (
    id               TEXT PRIMARY KEY,
    agent_id         TEXT NOT NULL,
    title            TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'active',
    cadence          TEXT NOT NULL DEFAULT 'none',
    progress         INTEGER NOT NULL DEFAULT 0,
    next_review_at   TEXT,
    data             TEXT NOT NULL DEFAULT '{}',
    created_at       TEXT NOT NULL,
    closed_at        TEXT,
    FOREIGN KEY(agent_id) REFERENCES agent_os_agents(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_os_goals_agent
    ON agent_os_goals(agent_id, status, created_at);

CREATE TABLE IF NOT EXISTS agent_os_tasks (
    id             TEXT PRIMARY KEY,
    agent_id       TEXT NOT NULL,
    goal_id        TEXT,
    group_id       TEXT,
    thread_id      TEXT,
    title          TEXT NOT NULL,
    status         TEXT NOT NULL DEFAULT 'backlog',
    priority       INTEGER NOT NULL DEFAULT 0,
    origin         TEXT NOT NULL DEFAULT 'user',
    parent_task_id TEXT,
    due_at         TEXT,
    data           TEXT NOT NULL DEFAULT '{}',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    FOREIGN KEY(agent_id) REFERENCES agent_os_agents(id) ON DELETE CASCADE,
    FOREIGN KEY(goal_id) REFERENCES agent_os_goals(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_os_tasks_agent
    ON agent_os_tasks(agent_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_os_tasks_goal
    ON agent_os_tasks(goal_id, status);
CREATE INDEX IF NOT EXISTS idx_agent_os_tasks_due
    ON agent_os_tasks(due_at);

CREATE TABLE IF NOT EXISTS agent_os_runs (
    id          TEXT PRIMARY KEY,
    agent_id    TEXT NOT NULL,
    task_id     TEXT,
    thread_id   TEXT,
    provider    TEXT NOT NULL DEFAULT '',
    model       TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'queued',
    input       TEXT NOT NULL DEFAULT '',
    output      TEXT NOT NULL DEFAULT '',
    trace       TEXT NOT NULL DEFAULT '[]',
    usage       TEXT NOT NULL DEFAULT '{}',
    artifacts   TEXT NOT NULL DEFAULT '[]',
    error       TEXT NOT NULL DEFAULT '',
    data        TEXT NOT NULL DEFAULT '{}',
    started_at  TEXT,
    finished_at TEXT,
    review_id   TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    FOREIGN KEY(agent_id) REFERENCES agent_os_agents(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_os_runs_agent
    ON agent_os_runs(agent_id, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_os_runs_thread
    ON agent_os_runs(thread_id, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_os_runs_status
    ON agent_os_runs(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_agent_os_runs_task
    ON agent_os_runs(task_id, created_at);

CREATE TABLE IF NOT EXISTS agent_os_reviews (
    id         TEXT PRIMARY KEY,
    run_id     TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'outcome',
    title      TEXT NOT NULL DEFAULT '',
    summary    TEXT NOT NULL DEFAULT '',
    evidence   TEXT NOT NULL DEFAULT '{}',
    status     TEXT NOT NULL DEFAULT 'pending',
    decision   TEXT NOT NULL DEFAULT '',
    decided_at TEXT,
    decided_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY(run_id) REFERENCES agent_os_runs(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_os_reviews_status
    ON agent_os_reviews(status, created_at);

CREATE TABLE IF NOT EXISTS agent_os_triggers (
    id                TEXT PRIMARY KEY,
    target_type       TEXT NOT NULL,
    target_id         TEXT NOT NULL,
    kind              TEXT NOT NULL DEFAULT 'schedule',
    schedule          TEXT NOT NULL DEFAULT '',
    enabled           INTEGER NOT NULL DEFAULT 1,
    next_fire_at      TEXT,
    last_fire_at      TEXT,
    data              TEXT NOT NULL DEFAULT '{}',
    created_at        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_os_triggers_next
    ON agent_os_triggers(enabled, next_fire_at);

CREATE TABLE IF NOT EXISTS agent_os_policy_rules (
    id               TEXT PRIMARY KEY,
    agent_id         TEXT NOT NULL,
    action_class     TEXT NOT NULL,
    resource_pattern TEXT NOT NULL DEFAULT '',
    decision         TEXT NOT NULL DEFAULT 'ask',
    scope            TEXT NOT NULL DEFAULT 'agent',
    conditions       TEXT NOT NULL DEFAULT '{}',
    created_at       TEXT NOT NULL,
    FOREIGN KEY(agent_id) REFERENCES agent_os_agents(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_os_policy_agent
    ON agent_os_policy_rules(agent_id, action_class);

CREATE TABLE IF NOT EXISTS agent_os_policy_audit (
    id           TEXT PRIMARY KEY,
    agent_id     TEXT NOT NULL,
    run_id       TEXT,
    task_id      TEXT,
    tool         TEXT NOT NULL DEFAULT '',
    args_digest  TEXT NOT NULL DEFAULT '',
    action_class TEXT NOT NULL DEFAULT '',
    decision     TEXT NOT NULL DEFAULT '',
    scope        TEXT NOT NULL DEFAULT '',
    user_decision TEXT NOT NULL DEFAULT '',
    reason       TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_os_audit_agent
    ON agent_os_policy_audit(agent_id, created_at);

CREATE TABLE IF NOT EXISTS agent_os_threads (
    id                  TEXT PRIMARY KEY,
    agent_id            TEXT NOT NULL,
    group_id            TEXT,
    kind                TEXT NOT NULL DEFAULT 'chat',
    provider_session_id TEXT NOT NULL DEFAULT '',
    title               TEXT NOT NULL DEFAULT '',
    status              TEXT NOT NULL DEFAULT 'active',
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    FOREIGN KEY(agent_id) REFERENCES agent_os_agents(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_os_threads_agent
    ON agent_os_threads(agent_id, updated_at);

CREATE TABLE IF NOT EXISTS agent_os_messages (
    id          TEXT PRIMARY KEY,
    thread_id   TEXT NOT NULL,
    author_kind TEXT NOT NULL DEFAULT 'user',
    author_id   TEXT NOT NULL DEFAULT '',
    role        TEXT NOT NULL DEFAULT 'user',
    content     TEXT NOT NULL DEFAULT '',
    attachments TEXT NOT NULL DEFAULT '[]',
    task_id     TEXT,
    reply_to    TEXT,
    reactions   TEXT NOT NULL DEFAULT '[]',
    created_at  TEXT NOT NULL,
    edited_at   TEXT,
    deleted_at  TEXT,
    FOREIGN KEY(thread_id) REFERENCES agent_os_threads(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_os_messages_thread
    ON agent_os_messages(thread_id, created_at);

CREATE TABLE IF NOT EXISTS agent_os_groups (
    id            TEXT PRIMARY KEY,
    kind          TEXT NOT NULL DEFAULT 'team',
    name          TEXT NOT NULL,
    purpose       TEXT NOT NULL DEFAULT '',
    lead_agent_id TEXT,
    members       TEXT NOT NULL DEFAULT '[]',
    status        TEXT NOT NULL DEFAULT 'active',
    memory        TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_os_groups_kind
    ON agent_os_groups(kind, status);

CREATE TABLE IF NOT EXISTS agent_os_group_members (
    group_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    role     TEXT NOT NULL DEFAULT 'member',
    joined_at TEXT NOT NULL,
    PRIMARY KEY(group_id, agent_id),
    FOREIGN KEY(group_id) REFERENCES agent_os_groups(id) ON DELETE CASCADE,
    FOREIGN KEY(agent_id) REFERENCES agent_os_agents(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS agent_os_memory (
    id           TEXT PRIMARY KEY,
    agent_id     TEXT NOT NULL,
    scope        TEXT NOT NULL DEFAULT 'agent',
    type         TEXT NOT NULL DEFAULT 'fact',
    content      TEXT NOT NULL,
    source       TEXT NOT NULL DEFAULT '',
    confidence   REAL NOT NULL DEFAULT 0.5,
    last_used_at TEXT,
    expires_at   TEXT,
    created_at   TEXT NOT NULL,
    FOREIGN KEY(agent_id) REFERENCES agent_os_agents(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_agent_os_memory_agent
    ON agent_os_memory(agent_id, scope, created_at);
"""


_V2 = """
CREATE INDEX IF NOT EXISTS idx_agent_os_runs_task
    ON agent_os_runs(task_id, created_at);
"""

_V3 = """
CREATE TABLE IF NOT EXISTS agent_os_trigger_fires (
    trigger_id    TEXT NOT NULL,
    scheduled_for TEXT NOT NULL,
    fired_at      TEXT NOT NULL,
    task_id       TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'fired',
    detail        TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(trigger_id, scheduled_for)
);
CREATE INDEX IF NOT EXISTS idx_agent_os_trigger_fires_time
    ON agent_os_trigger_fires(trigger_id, fired_at);
"""

_V4 = """
CREATE TABLE IF NOT EXISTS agent_os_desk_state (
    agent_id   TEXT PRIMARY KEY,
    state      TEXT NOT NULL DEFAULT 'idle',
    takeover   TEXT NOT NULL DEFAULT 'agent',
    detail     TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_os_desk_actions (
    id         TEXT PRIMARY KEY,
    agent_id   TEXT NOT NULL,
    run_id     TEXT NOT NULL DEFAULT '',
    kind       TEXT NOT NULL DEFAULT 'desk',
    action     TEXT NOT NULL DEFAULT '',
    target     TEXT NOT NULL DEFAULT '',
    detail     TEXT NOT NULL DEFAULT '',
    screenshot TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_os_desk_actions_agent
    ON agent_os_desk_actions(agent_id, created_at);

CREATE TABLE IF NOT EXISTS agent_os_teach_sessions (
    id         TEXT PRIMARY KEY,
    agent_id   TEXT NOT NULL,
    title      TEXT NOT NULL DEFAULT '',
    status     TEXT NOT NULL DEFAULT 'recording',
    actions    TEXT NOT NULL DEFAULT '[]',
    draft      TEXT NOT NULL DEFAULT '{}',
    skill_id   TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_os_teach_agent
    ON agent_os_teach_sessions(agent_id, created_at);
"""

_V5 = """
ALTER TABLE agent_os_memory ADD COLUMN status TEXT NOT NULL DEFAULT 'confirmed';
"""

_V14 = """
ALTER TABLE agent_os_trigger_fires ADD COLUMN source TEXT NOT NULL DEFAULT '';
"""

_V13 = """
CREATE TABLE IF NOT EXISTS agent_os_delivery_meta (
    delivery_id     TEXT PRIMARY KEY,
    request_id      TEXT NOT NULL DEFAULT '',
    parent_agent_id TEXT NOT NULL DEFAULT '',
    parent_thread_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_agent_os_delivery_meta_request
    ON agent_os_delivery_meta(request_id);

CREATE TABLE IF NOT EXISTS agent_os_delivery_batches (
    request_id       TEXT PRIMARY KEY,
    parent_agent_id  TEXT NOT NULL,
    parent_thread_id TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'waiting',
    parent_run_id    TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL,
    aggregated_at    TEXT
);
"""

_V12 = """
CREATE TABLE IF NOT EXISTS agent_os_routine_flows (
    id              TEXT PRIMARY KEY,
    routine_id      TEXT NOT NULL,
    target_agent_id TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE(routine_id, target_agent_id)
);
CREATE INDEX IF NOT EXISTS idx_agent_os_routine_flows_routine
    ON agent_os_routine_flows(routine_id);

CREATE TABLE IF NOT EXISTS agent_os_webhook_receipts (
    route_id    TEXT NOT NULL,
    delivery_id TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'fired',
    task_id     TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    PRIMARY KEY(route_id, delivery_id)
);
"""

_V11 = """
CREATE TABLE IF NOT EXISTS agent_os_subagents (
    id              TEXT PRIMARY KEY,
    parent_run_id   TEXT NOT NULL,
    parent_agent_id TEXT NOT NULL,
    child_agent_id  TEXT NOT NULL,
    child_run_id    TEXT NOT NULL DEFAULT '',
    child_thread_id TEXT NOT NULL DEFAULT '',
    depth           INTEGER NOT NULL DEFAULT 1,
    status          TEXT NOT NULL DEFAULT 'queued',
    brief           TEXT NOT NULL DEFAULT '',
    result          TEXT NOT NULL DEFAULT '',
    error           TEXT NOT NULL DEFAULT '',
    created_at      TEXT NOT NULL,
    finished_at     TEXT
);
CREATE INDEX IF NOT EXISTS idx_agent_os_subagents_parent
    ON agent_os_subagents(parent_run_id, created_at);
"""

_V10 = """
CREATE TABLE IF NOT EXISTS agent_os_deliveries (
    id                TEXT PRIMARY KEY,
    agent_id          TEXT NOT NULL,
    thread_id         TEXT NOT NULL DEFAULT '',
    task_id           TEXT NOT NULL DEFAULT '',
    lane              TEXT NOT NULL DEFAULT 'chat',
    client_message_id TEXT NOT NULL DEFAULT '',
    idempotency_key   TEXT NOT NULL UNIQUE,
    text              TEXT NOT NULL DEFAULT '',
    attachments       TEXT NOT NULL DEFAULT '[]',
    status            TEXT NOT NULL DEFAULT 'queued',
    hold_reason       TEXT NOT NULL DEFAULT '',
    attempts          INTEGER NOT NULL DEFAULT 0,
    run_id            TEXT NOT NULL DEFAULT '',
    message_id        TEXT NOT NULL DEFAULT '',
    answer            TEXT NOT NULL DEFAULT '',
    error             TEXT NOT NULL DEFAULT '',
    created_at        TEXT NOT NULL,
    started_at        TEXT,
    finished_at       TEXT
);
CREATE INDEX IF NOT EXISTS idx_agent_os_deliveries_agent
    ON agent_os_deliveries(agent_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_os_deliveries_thread
    ON agent_os_deliveries(thread_id, created_at);
"""

_V9 = """
CREATE TABLE IF NOT EXISTS agent_os_waits (
    id         TEXT PRIMARY KEY,
    agent_id   TEXT NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    routine_id TEXT NOT NULL DEFAULT '',
    status     TEXT NOT NULL DEFAULT 'open',
    created_at TEXT NOT NULL,
    woken_at   TEXT,
    closed_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_agent_os_waits_agent
    ON agent_os_waits(agent_id, status, created_at);
"""

_V8 = """
CREATE TABLE IF NOT EXISTS agent_os_group_reads (
    group_id        TEXT NOT NULL,
    member_id       TEXT NOT NULL,
    last_message_id TEXT NOT NULL DEFAULT '',
    updated_at      TEXT NOT NULL,
    PRIMARY KEY(group_id, member_id)
);
"""

_V7 = """
CREATE TABLE IF NOT EXISTS agent_os_group_receipts (
    operation_id TEXT PRIMARY KEY,
    group_id     TEXT NOT NULL,
    actor_id     TEXT NOT NULL DEFAULT '',
    kind         TEXT NOT NULL,
    result_id    TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_os_group_receipts_group
    ON agent_os_group_receipts(group_id, created_at);
"""

_V6 = """
CREATE TABLE IF NOT EXISTS agent_os_imports (
    source      TEXT NOT NULL,
    legacy_key  TEXT NOT NULL,
    target_id   TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    PRIMARY KEY(source, legacy_key)
);
"""


def _connect() -> sqlite3.Connection:
    from palimind.storage import state_store

    return state_store.state_connection()


def ensure_schema(conn: sqlite3.Connection | None = None) -> sqlite3.Connection:
    """Create/migrate the Agent OS tables and return the connection.

    Passing a connection lets callers keep one transaction across a service
    operation.  Without one, a fresh ``state_connection`` is returned.
    """
    if conn is None:
        own = True
        conn = _connect()
    else:
        own = False
    path = _db_key()
    if path in _ready:
        try:
            # The DB file can be deleted while the process runs; verify the
            # schema is still there instead of trusting a stale process cache.
            conn.execute("SELECT 1 FROM agent_os_agents LIMIT 1")
            return conn
        except sqlite3.OperationalError:
            _ready.discard(path)

    try:
        current = _current_version(conn)
        if current < 1:
            conn.executescript(_V1)
            current = 1
        if current < 2:
            conn.executescript(_V2)
            current = 2
        if current < 3:
            conn.executescript(_V3)
            current = 3
        if current < 4:
            conn.executescript(_V4)
            current = 4
        if current < 5:
            # Older databases may already have the column if a crash happened
            # between the ALTER and the version write; tolerate that.
            try:
                conn.executescript(_V5)
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
            current = 5
        if current < 6:
            conn.executescript(_V6)
            current = 6
        if current < 7:
            conn.executescript(_V7)
            current = 7
        if current < 8:
            conn.executescript(_V8)
            current = 8
        if current < 9:
            conn.executescript(_V9)
            current = 9
        if current < 10:
            conn.executescript(_V10)
            current = 10
        if current < 11:
            conn.executescript(_V11)
            current = 11
        if current < 12:
            conn.executescript(_V12)
            current = 12
        if current < 13:
            conn.executescript(_V13)
            current = 13
        if current < 14:
            conn.executescript(_V14)
            current = 14
        conn.execute("DELETE FROM agent_os_schema_version")
        conn.execute("INSERT INTO agent_os_schema_version(version) VALUES (?)", (current,))
        conn.commit()
        _ready.add(path)
    except Exception:
        if own:
            conn.close()
        raise
    return conn


def _db_key() -> str:
    from palimind.storage.state_store import state_db_path

    return str(state_db_path())


def _current_version(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT MAX(version) FROM agent_os_schema_version").fetchone()
    except sqlite3.OperationalError:
        return 0
    try:
        return int(row[0] or 0) if row else 0
    except (TypeError, ValueError):
        return 0


def schema_version(conn: sqlite3.Connection | None = None) -> int:
    conn = ensure_schema(conn)
    return _current_version(conn)


def reset_for_tests() -> None:
    _ready.clear()


def describe(path: Path | None = None) -> dict[str, Any]:
    conn = ensure_schema()
    try:
        db_file = path
        if db_file is None:
            from palimind.storage.state_store import state_db_path

            db_file = state_db_path()
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'agent_os_%' "
            "ORDER BY name"
        ).fetchall()
        return {
            "path": str(db_file),
            "version": _current_version(conn),
            "tables": [row["name"] for row in rows],
        }
    finally:
        conn.close()
