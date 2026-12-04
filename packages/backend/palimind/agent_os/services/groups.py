"""Groups (teams/channels), shared timelines, task ownership and handoff."""

from __future__ import annotations

from typing import Any

from palimind.agent_os.domain import events as ev
from palimind.agent_os.domain import ids
from palimind.agent_os.domain.errors import ConflictError, ValidationError
from palimind.agent_os.domain.models import AgentStatus, Group, GroupKind, TaskStatus
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import read_models
from palimind.agent_os.services import work as work_service
from palimind.agent_os.store import agents as agent_store
from palimind.agent_os.store import groups as group_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import work as work_store


def _publish(event_type: str, data: dict[str, Any]) -> None:
    try:
        ev.publish_sync(event_type, data)
    except Exception:  # noqa: BLE001
        pass


def _member_view(member: dict[str, Any]) -> dict[str, Any]:
    agent = agent_store.get_agent(str(member.get("agent_id") or ""))
    return {
        **member,
        "agent": read_models.agent_ref(agent),
    }


def group_view(group: Group) -> dict[str, Any]:
    tasks = work_store.list_tasks(group_id=group.id, limit=100)[0]
    messages = group_store.list_messages(group, limit=100)
    lead = agent_store.get_agent(group.lead_agent_id) if group.lead_agent_id else None
    return {
        **group.to_dict(),
        "lead": read_models.agent_ref(lead),
        "members": [_member_view(item) for item in group.members],
        "task_count": len(tasks),
        "message_count": len(messages),
    }


def list_groups(agent_id: str = "", *, kind: str = "") -> list[dict[str, Any]]:
    groups = group_store.list_groups(kind=kind)
    if agent_id:
        groups = [
            group
            for group in groups
            if any(str(item.get("agent_id")) == agent_id for item in group.members)
        ]
    return [group_view(group) for group in groups]


def get_group(group_id: str) -> dict[str, Any]:
    return group_view(group_store.require_group(group_id))


def create_group(payload: dict[str, Any]) -> dict[str, Any]:
    kind = str(payload.get("kind") or "team")
    try:
        kind_value = GroupKind(kind)
    except ValueError as exc:
        raise ValidationError("kind must be team or channel") from exc
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValidationError("Group name is required")
    member_ids = [str(item) for item in (payload.get("members") or []) if str(item)]
    lead = str(payload.get("lead_agent_id") or "").strip()
    if lead and lead not in member_ids:
        member_ids.insert(0, lead)
    if member_ids:
        for agent_id in member_ids:
            agent_service.get_agent(agent_id)
        lead = lead or member_ids[0]
    members = [
        {
            "agent_id": agent_id,
            "role": "lead" if agent_id == lead else "member",
        }
        for agent_id in member_ids
    ]
    group = group_store.new_group(
        kind=kind_value,
        name=name,
        purpose=str(payload.get("purpose") or ""),
        lead_agent_id=lead,
        members=members,
    )
    group_store.create_group(group)
    _publish(ev.WORK_CHANGED, {"scope": "group", "id": group.id})
    return group_view(group)


def update_group(group_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    group = group_store.require_group(group_id)
    if "name" in payload:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValidationError("Group name cannot be empty")
        group.name = name
    if "purpose" in payload:
        group.purpose = str(payload.get("purpose") or "")
    if "lead_agent_id" in payload:
        lead = str(payload.get("lead_agent_id") or "")
        if lead and not any(str(item.get("agent_id")) == lead for item in group.members):
            raise ValidationError("The lead must be a group member")
        group.lead_agent_id = lead
        for member in group.members:
            member["role"] = "lead" if str(member.get("agent_id")) == lead else "member"
    if "memory" in payload and isinstance(payload.get("memory"), dict):
        group.memory = dict(payload["memory"])
    if "status" in payload:
        group.status = str(payload.get("status") or "active")
    group_store.update_group(group)
    _publish(ev.WORK_CHANGED, {"scope": "group", "id": group.id})
    return group_view(group)


def delete_group(group_id: str) -> dict[str, Any]:
    group_store.require_group(group_id)
    deleted = group_store.delete_group(group_id)
    _publish(ev.WORK_CHANGED, {"scope": "group", "id": group_id, "deleted": True})
    return {"deleted": deleted, "group_id": group_id}


def add_member(group_id: str, agent_id: str, *, role: str = "member") -> dict[str, Any]:
    agent_service.get_agent(agent_id)
    group = group_store.add_member(group_id, agent_id, role=role)
    _publish(ev.WORK_CHANGED, {"scope": "group", "id": group.id})
    return group_view(group)


def remove_member(group_id: str, agent_id: str) -> dict[str, Any]:
    group = group_store.remove_member(group_id, agent_id)
    _publish(ev.WORK_CHANGED, {"scope": "group", "id": group.id})
    return group_view(group)


def list_messages(group_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
    group = group_store.require_group(group_id)
    messages = group_store.list_messages(group, limit=limit)
    out = []
    for message in messages:
        author = agent_store.get_agent(message.author_id) if message.author_kind == "agent" else None
        out.append(
            {
                **message.to_dict(),
                "author": (
                    read_models.agent_ref(author)
                    if author is not None
                    else {"id": message.author_id or "user", "name": "You", "display_name": "You"}
                ),
            }
        )
    return out


def post_message(group_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    group = group_store.require_group(group_id)
    content = str(payload.get("text") or payload.get("content") or "").strip()
    if not content:
        raise ValidationError("Message text is required")
    author_kind = str(payload.get("author_kind") or "user")
    author_id = str(payload.get("author_id") or "user")
    operation_id = str(payload.get("operation_id") or "").strip()
    if operation_id:
        receipt = group_store.get_receipt(operation_id)
        if receipt is not None:
            from palimind.agent_os.store import threads as thread_store

            existing = thread_store.get_message(str(receipt.get("result_id") or ""))
            if existing is not None:
                return {**existing.to_dict(), "duplicate": True}
    if author_kind == "agent":
        agent_service.get_agent(author_id)
    message = group_store.post_message(
        group,
        author_kind=author_kind,
        author_id=author_id,
        content=content,
        task_id=str(payload.get("task_id") or ""),
    )
    group_store.put_receipt(
        operation_id,
        group_id=group.id,
        actor_id=author_id,
        kind="message",
        result_id=message.id,
    )
    _publish(
        ev.GROUP_MESSAGE,
        {"group_id": group.id, "message_id": message.id, "author_id": author_id},
    )
    return message.to_dict()


def _ensure_member(group: Group, agent_id: str) -> None:
    if not any(str(item.get("agent_id")) == agent_id for item in group.members):
        raise ValidationError("That agent is not a member of this group")


def _open_tasks(group: Group) -> list[Any]:
    open_statuses = {
        TaskStatus.BACKLOG,
        TaskStatus.QUEUED,
        TaskStatus.RUNNING,
        TaskStatus.WAITING,
        TaskStatus.REVIEW,
    }
    return [
        task
        for task in work_store.list_tasks(group_id=group.id, limit=200)[0]
        if task.status in open_statuses
    ]


def _available_members(group: Group) -> list[str]:
    available: list[str] = []
    for member in group.members:
        agent_id = str(member.get("agent_id") or "")
        agent = agent_store.get_agent(agent_id) if agent_id else None
        if agent is None or agent.archived_at or agent.status == AgentStatus.WORKING:
            continue
        available.append(agent_id)
    return available


def route_message(group_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Pick one owner without a model.

    Order matches OpenBot: explicit recipient, task, reply author, the sole
    open task, the sole available member, then the lead.  Only the last case
    needs judgement; the caller can then run the lead's normal task turn.
    """
    group = group_store.require_group(group_id)
    explicit = str(payload.get("agent_id") or "").strip()
    if explicit:
        _ensure_member(group, explicit)
        return {"agent_id": explicit, "reason": "explicit_recipient", "group_id": group_id}

    task_id = str(payload.get("task_id") or "").strip()
    if task_id:
        task = work_store.get_task(task_id)
        if task is not None and str(task.group_id or "") == group_id:
            _ensure_member(group, str(task.agent_id))
            return {
                "agent_id": str(task.agent_id),
                "reason": "existing_task",
                "task_id": task.id,
                "group_id": group_id,
            }

    reply_to = str(payload.get("reply_to") or "").strip()
    if reply_to:
        from palimind.agent_os.store import threads as thread_store

        message = thread_store.get_message(reply_to)
        if message is not None:
            if message.task_id:
                task = work_store.get_task(message.task_id)
                if task is not None and str(task.group_id or "") == group_id:
                    _ensure_member(group, str(task.agent_id))
                    return {
                        "agent_id": str(task.agent_id),
                        "reason": "reply_task",
                        "task_id": task.id,
                        "group_id": group_id,
                    }
            if message.author_kind == "agent" and message.author_id:
                if any(str(item.get("agent_id")) == message.author_id for item in group.members):
                    return {
                        "agent_id": message.author_id,
                        "reason": "reply_author",
                        "group_id": group_id,
                    }

    open_tasks = _open_tasks(group)
    if len(open_tasks) == 1:
        task = open_tasks[0]
        return {
            "agent_id": str(task.agent_id),
            "reason": "sole_open_task",
            "task_id": task.id,
            "group_id": group_id,
        }

    available = _available_members(group)
    if len(available) == 1:
        return {
            "agent_id": available[0],
            "reason": "sole_available_member",
            "group_id": group_id,
        }

    if group.lead_agent_id:
        return {
            "agent_id": group.lead_agent_id,
            "reason": "lead_routing",
            "group_id": group_id,
            "needs_model_decision": True,
        }
    raise ValidationError("channelLeadRequired")


def create_group_task(group_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    group = group_store.require_group(group_id)
    if str(group.status or "active") != "active":
        raise ValidationError(f"Channel is {group.status}; resume or restore it first.")
    operation_id = str(payload.get("operation_id") or "").strip()
    if operation_id:
        receipt = group_store.get_receipt(operation_id)
        if receipt is not None and str(receipt.get("kind")) == "task":
            return work_service.get_task(str(receipt.get("result_id") or ""))
    route = route_message(group_id, payload)
    agent_id = str(route["agent_id"])
    metadata = dict(payload.get("metadata") or {})
    metadata.setdefault("revision", 1)
    metadata.setdefault("routing_reason", route.get("reason"))
    task = work_service.create_task(
        agent_id,
        {
            **payload,
            "group_id": group_id,
            "origin": payload.get("origin") or "channel",
            "metadata": metadata,
        },
    )
    group_store.put_receipt(
        operation_id,
        group_id=group_id,
        actor_id=str(payload.get("author_id") or "user"),
        kind="task",
        result_id=task["id"],
    )
    _publish(ev.GROUP_TASK, {"group_id": group_id, "task_id": task["id"], "agent_id": agent_id})
    if not payload.get("silent"):
        group_store.post_message(
            group,
            author_kind="system",
            author_id="system",
            content=f"Task assigned to {task['agent']['display_name'] or task['agent']['name']}: {task['title']}",
            task_id=task["id"],
        )
    return task


def _stop_group_work(group: Group) -> int:
    stopped = 0
    for task in _open_tasks(group):
        if task.status in (TaskStatus.RUNNING, TaskStatus.WAITING):
            try:
                work_service.stop_task(task.id)
                stopped += 1
            except Exception:  # noqa: BLE001 - a task may have just finished
                continue
    return stopped


def stop_channel(group_id: str) -> dict[str, Any]:
    """Pause intake and stop active work; queued tasks wait for resume."""
    group = group_store.require_group(group_id)
    group.status = "paused"
    group_store.update_group(group)
    stopped = _stop_group_work(group)
    _publish(ev.WORK_CHANGED, {"scope": "group", "id": group.id, "status": "paused"})
    return {"group": group_view(group), "stopped": stopped}


def resume_channel(group_id: str) -> dict[str, Any]:
    group = group_store.require_group(group_id)
    group.status = "active"
    group_store.update_group(group)
    _publish(ev.WORK_CHANGED, {"scope": "group", "id": group.id, "status": "active"})
    return {"group": group_view(group)}


def archive_channel(group_id: str) -> dict[str, Any]:
    group = group_store.require_group(group_id)
    stopped = _stop_group_work(group)
    group.status = "archived"
    group_store.update_group(group)
    _publish(ev.WORK_CHANGED, {"scope": "group", "id": group.id, "status": "archived"})
    return {"group": group_view(group), "stopped": stopped}


def restore_channel(group_id: str) -> dict[str, Any]:
    group = group_store.require_group(group_id)
    group.status = "active"
    group_store.update_group(group)
    _publish(ev.WORK_CHANGED, {"scope": "group", "id": group.id, "status": "active"})
    return {"group": group_view(group)}


def reassign_channel_task(
    group_id: str, task_id: str, agent_id: str, expected_revision: int | None = None
) -> dict[str, Any]:
    return assign_task(group_id, task_id, agent_id, expected_revision=expected_revision)


def mark_read(group_id: str, member_id: str, last_message_id: str) -> dict[str, Any]:
    group = group_store.require_group(group_id)
    _ensure_member(group, member_id)
    return group_store.set_read_position(group.id, member_id, last_message_id)


def read_positions(group_id: str) -> list[dict[str, Any]]:
    group = group_store.require_group(group_id)
    messages = group_store.list_messages(group, limit=500)
    order = {message.id: index for index, message in enumerate(messages)}
    positions = {item["member_id"]: item for item in group_store.list_read_positions(group.id)}
    out: list[dict[str, Any]] = []
    for member in group.members:
        member_id = str(member.get("agent_id") or "")
        position = positions.get(member_id) or {
            "group_id": group.id,
            "member_id": member_id,
            "last_message_id": "",
            "updated_at": "",
        }
        last = str(position.get("last_message_id") or "")
        unread = len(messages) if not last else max(0, len(messages) - (order.get(last, -1) + 1))
        out.append({**position, "unread": unread})
    return out


def _terminal(task: Any) -> bool:
    return task.status.value in {"completed", "failed", "cancelled", "review"}


def dispatch_message(group_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Post a channel message and start one owned task for it.

    A repeated ``operation_id`` returns the first message/task pair.  The task
    is queued with ``auto_run`` so the trigger engine starts it when the owner
    has capacity; tests can call ``work.run_task_and_wait`` directly.
    """
    group = group_store.require_group(group_id)
    if str(group.status or "active") != "active":
        raise ValidationError(f"Channel is {group.status}; resume or restore it first.")
    text = str(payload.get("text") or payload.get("content") or "").strip()
    if not text:
        raise ValidationError("Message text is required")
    operation_id = str(payload.get("operation_id") or "").strip()
    if operation_id:
        receipt = group_store.get_receipt(operation_id)
        if receipt is not None and str(receipt.get("kind")) == "dispatch":
            task = work_service.get_task(str(receipt.get("result_id") or ""))
            message_id = str(task.get("metadata", {}).get("channel_message_id") or "")
            from palimind.agent_os.store import threads as thread_store

            message = thread_store.get_message(message_id) if message_id else None
            return {
                "message": message.to_dict() if message is not None else None,
                "task": task,
                "duplicate": True,
            }

    message = post_message(
        group_id,
        {
            **payload,
            "operation_id": f"{operation_id}:message" if operation_id else "",
            "author_kind": payload.get("author_kind") or "user",
            "author_id": payload.get("author_id") or "user",
        },
    )
    request_id = str(payload.get("request_id") or ids.new_id("request"))
    route = route_message(group_id, {**payload, "text": text})
    metadata = {
        "channel": True,
        "request_id": request_id,
        "channel_message_id": message["id"],
        "reply_to": message["id"],
        "needs_review": False,
        "routing_reason": route.get("reason"),
        "auto_run": True,
    }
    task = create_group_task(
        group_id,
        {
            "title": text.splitlines()[0][:120],
            "brief": text,
            "agent_id": route["agent_id"],
            "origin": "channel",
            "status": "queued",
            "metadata": metadata,
            "operation_id": f"{operation_id}:task" if operation_id else "",
            "silent": True,
        },
    )
    group_store.put_receipt(
        operation_id,
        group_id=group.id,
        actor_id=str(payload.get("author_id") or "user"),
        kind="dispatch",
        result_id=str(task["id"]),
    )
    _publish(
        ev.GROUP_TASK,
        {"group_id": group_id, "task_id": task["id"], "agent_id": route["agent_id"]},
    )
    return {"message": message, "task": task, "route": route, "request_id": request_id}


def on_task_finalized(task: Any, run: Any) -> None:
    """Close the channel loop: post the answer and aggregate multi-member replies."""
    if not str(task.group_id or ""):
        return
    group = group_store.get_group(task.group_id)
    if group is None or group.kind != GroupKind.CHANNEL:
        return
    if not bool(task.metadata.get("channel")):
        return
    if bool(task.metadata.get("channel_result_posted")):
        return
    output = str(getattr(run, "output", "") or "").strip()
    if not output:
        output = task.error or "(no answer)"
    agent = agent_store.get_agent(task.agent_id)
    group_store.post_message(
        group,
        author_kind="agent",
        author_id=task.agent_id,
        content=output[:8000],
        task_id=task.id,
    )
    task.metadata["channel_result_posted"] = True
    request_id = str(task.metadata.get("request_id") or "")
    if request_id:
        memory = dict(group.memory or {})
        requests = dict(memory.get("channel_requests") or {})
        entry = dict(requests.get(request_id) or {})
        results = dict(entry.get("results") or {})
        results[task.id] = {
            "agent_id": task.agent_id,
            "agent_name": agent.label if agent is not None else task.agent_id,
            "output": output[:4000],
            "status": task.status.value,
        }
        entry["results"] = results
        entry["reply_to"] = str(task.metadata.get("reply_to") or "")
        requests[request_id] = entry
        memory["channel_requests"] = requests
        group.memory = memory
        group_store.update_group(group)
    work_store.update_task(task)
    if request_id:
        _maybe_aggregate(group, task, request_id)


def _maybe_aggregate(group: Group, task: Any, request_id: str) -> None:
    siblings = [
        item
        for item in work_store.list_tasks(group_id=group.id, limit=500)[0]
        if str(item.metadata.get("request_id") or "") == request_id
    ]
    if not siblings or not all(_terminal(item) for item in siblings):
        return
    memory = dict(group.memory or {})
    requests = dict(memory.get("channel_requests") or {})
    entry = dict(requests.get(request_id) or {})
    if entry.get("aggregated"):
        return
    results = dict(entry.get("results") or {})
    lines = [
        f"- {item.get('agent_name') or item.get('agent_id')}: "
        f"{(item.get('output') or '(no answer)').strip()[:1200]}"
        for item in results.values()
    ]
    body = "Replies to request:\n" + ("\n".join(lines) if lines else "- (no answers)")
    group_store.post_message(
        group,
        author_kind="system",
        author_id="system",
        content=body,
        task_id=task.id,
    )
    entry["aggregated"] = True
    requests[request_id] = entry
    memory["channel_requests"] = requests
    group.memory = memory
    group_store.update_group(group)
    _publish(
        ev.GROUP_MESSAGE,
        {"group_id": group.id, "request_id": request_id, "aggregated": True},
    )
    # Relay the combined answer to an agent requester as a later message.
    reply_to = str(entry.get("reply_to") or "")
    if reply_to:
        from palimind.agent_os.store import threads as thread_store

        original = thread_store.get_message(reply_to)
        if original is not None and original.author_kind == "agent" and original.author_id:
            from palimind.agent_os.domain.models import Message

            target = thread_store.ensure_thread(original.author_id)
            thread_store.append_message(
                Message(
                    id=ids.message_id(),
                    thread_id=target.id,
                    author_kind="agent",
                    author_id=task.agent_id,
                    role="user",
                    content=f"[Channel reply]\n{body}",
                )
            )


def assign_task(
    group_id: str,
    task_id: str,
    agent_id: str,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    group = group_store.require_group(group_id)
    _ensure_member(group, agent_id)
    task = work_store.require_task(task_id)
    current_revision = int(task.metadata.get("revision") or 1)
    if expected_revision is not None and int(expected_revision) != current_revision:
        raise ConflictError(
            f"Task revision changed (expected {expected_revision}, now {current_revision})"
        )
    if task.agent_id != agent_id:
        task = work_store.require_task(work_service.reassign_task(task_id, agent_id)["id"])
    else:
        task.metadata["revision"] = current_revision + 1
    task.group_id = group_id
    task.metadata["routing_reason"] = "reassign"
    work_store.update_task(task)
    view = work_service.get_task(task_id)
    group_store.post_message(
        group,
        author_kind="system",
        author_id="system",
        content=f"{view['agent']['display_name'] or view['agent']['name']} now owns: {view['title']}",
        task_id=task_id,
    )
    _publish(ev.GROUP_TASK, {"group_id": group_id, "task_id": task_id, "agent_id": agent_id})
    return view


def list_group_tasks(group_id: str) -> list[dict[str, Any]]:
    group_store.require_group(group_id)
    return [work_service.get_task(task.id) for task in work_store.list_tasks(group_id=group_id, limit=200)[0]]


def timeline(group_id: str, *, limit: int = 100) -> dict[str, Any]:
    group_store.require_group(group_id)
    messages = list_messages(group_id, limit=limit)
    tasks = list_group_tasks(group_id)
    items: list[dict[str, Any]] = []
    for message in messages:
        items.append(
            {
                "kind": "message",
                "id": message["id"],
                "at": message["created_at"],
                "text": message["content"],
                "author": message.get("author", {}),
                "task_id": message.get("task_id") or "",
            }
        )
    for task in tasks:
        items.append(
            {
                "kind": "task",
                "id": task["id"],
                "at": task["created_at"],
                "text": task["title"],
                "status": task["status"],
                "owner": task["agent"],
                "task_id": task["id"],
            }
        )
    items.sort(key=lambda item: str(item.get("at") or ""))
    return {"group_id": group_id, "items": items[-limit:]}


def handoff(task_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    parent = work_store.require_task(task_id)
    to_agent_id = str(payload.get("agent_id") or "")
    if not to_agent_id:
        raise ValidationError("Choose an agent to hand off to")
    agent_service.get_agent(to_agent_id)
    group_id = str(payload.get("group_id") or parent.group_id or "")
    group = group_store.require_group(group_id) if group_id else None
    if group is not None:
        _ensure_member(group, to_agent_id)
    parent_runs = run_store.list_runs(agent_id=parent.agent_id, task_id=parent.id, limit=1)
    latest = parent_runs[0] if parent_runs else None
    evidence = {
        "from_task_id": parent.id,
        "from_agent_id": parent.agent_id,
        "run_id": latest.id if latest is not None else "",
        "run_status": latest.status.value if latest is not None else "",
        "output": (latest.output if latest is not None else "")[:4000],
        "artifacts": list(latest.artifacts) if latest is not None else [],
    }
    instructions = str(payload.get("brief") or "").strip()
    context = evidence["output"]
    brief = instructions or f"Continue from {parent.title}."
    if context:
        brief += f"\n\nHandoff context:\n{context}"
    goal_id = ""
    if parent.goal_id:
        goal = work_store.get_goal(parent.goal_id)
        if goal is not None and goal.agent_id == to_agent_id:
            goal_id = goal.id
    child = work_service.create_task(
        to_agent_id,
        {
            "title": str(payload.get("title") or f"Handoff: {parent.title}")[:120],
            "brief": brief,
            "goal_id": goal_id,
            "group_id": group_id,
            "parent_task_id": parent.id,
            "origin": "agent",
            "status": str(payload.get("status") or "backlog"),
            "metadata": {"handoff": evidence, "handoff_of": parent.id},
        },
    )
    if group is not None:
        group_store.post_message(
            group,
            author_kind="system",
            author_id="system",
            content=(
                f"Handoff: {parent.title} → {child['agent']['display_name'] or child['agent']['name']}"
            ),
            task_id=child["id"],
        )
        _publish(
            ev.GROUP_TASK,
            {"group_id": group.id, "task_id": child["id"], "agent_id": to_agent_id},
        )
    _publish(
        ev.TASK_ASSIGNED,
        {
            "task_id": child["id"],
            "parent_task_id": parent.id,
            "agent_id": to_agent_id,
            "group_id": group_id,
        },
    )
    return {"parent": parent.to_dict(), "child": child, "evidence": evidence}


__all__ = [
    "add_member",
    "assign_task",
    "create_group",
    "create_group_task",
    "delete_group",
    "get_group",
    "group_view",
    "handoff",
    "list_group_tasks",
    "list_groups",
    "list_messages",
    "post_message",
    "remove_member",
    "timeline",
    "update_group",
]
