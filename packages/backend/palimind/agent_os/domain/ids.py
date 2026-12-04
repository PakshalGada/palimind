"""Stable, prefixed identifiers.

IDs are opaque strings so they survive JSON round-trips and are pleasant to
read in logs and API responses.  A UUID4 hex body gives collision resistance
without depending on SQLite row ids.
"""

from __future__ import annotations

import uuid

PREFIXES = {
    "agent": "ag",
    "thread": "thr",
    "message": "msg",
    "run": "run",
    "goal": "goal",
    "task": "task",
    "review": "rev",
    "trigger": "trg",
    "policy": "pol",
    "memory": "mem",
    "group": "grp",
    "section": "sec",
    "request": "req",
    "wait": "wait",
    "subagent": "sub",
    "event": "evt",
}


def new_id(kind: str) -> str:
    prefix = PREFIXES.get(kind, kind or "id")
    return f"{prefix}_{uuid.uuid4().hex}"


def agent_id() -> str:
    return new_id("agent")


def thread_id() -> str:
    return new_id("thread")


def message_id() -> str:
    return new_id("message")


def run_id() -> str:
    return new_id("run")


def goal_id() -> str:
    return new_id("goal")


def task_id() -> str:
    return new_id("task")


def review_id() -> str:
    return new_id("review")


def trigger_id() -> str:
    return new_id("trigger")


def policy_id() -> str:
    return new_id("policy")


def memory_id() -> str:
    return new_id("memory")


def group_id() -> str:
    return new_id("group")


def section_id() -> str:
    return new_id("section")


def event_id() -> str:
    return new_id("event")


def is_id(value: str, kind: str = "") -> bool:
    if not value or not isinstance(value, str):
        return False
    if kind:
        return value.startswith(f"{PREFIXES.get(kind, kind)}_")
    return any(value.startswith(f"{prefix}_") for prefix in PREFIXES.values())
