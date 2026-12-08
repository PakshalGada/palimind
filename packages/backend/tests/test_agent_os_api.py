"""HTTP contracts for ``/api/v2``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from palimind.agent_os.domain import events
from palimind.agent_os.services import chat
from palimind.agent_os.store import schema as schema_store
from palimind.storage import state_store


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    chat.reset_for_tests()

    from fastapi.testclient import TestClient

    import palimind.api_server as server

    with TestClient(server.app) as test_client:
        yield test_client

    chat.reset_for_tests()
    schema_store.reset_for_tests()
    state_store._initialised.clear()


def _payload(name: str = "api-alpha") -> dict[str, Any]:
    return {
        "name": name,
        "display_name": name.title(),
        "role": "Research analyst",
        "description": "Reads things",
        "model": {"provider": "fake", "model": "fake-large"},
        "capabilities": {"tool_packs": ["research"]},
        "policy": {"autonomy": "ask"},
    }


def test_agent_crud_routes(client) -> None:
    created = client.post("/api/v2/agents", json=_payload())
    assert created.status_code == 201
    agent_id = created.json()["agent"]["id"]
    assert created.json()["readiness"]["ready"] is True

    listed = client.get("/api/v2/agents").json()
    assert [item["id"] for item in listed["agents"]] == [agent_id]
    assert listed["agents"][0]["autonomy"] == "ask"

    fetched = client.get(f"/api/v2/agents/{agent_id}")
    assert fetched.status_code == 200
    assert fetched.json()["agent"]["name"] == "api-alpha"

    updated = client.patch(
        f"/api/v2/agents/{agent_id}",
        json={"display_name": "Renamed", "charter": {"instructions": "Be terse"}},
    )
    assert updated.status_code == 200
    assert updated.json()["agent"]["display_name"] == "Renamed"
    assert updated.json()["agent"]["charter"]["instructions"] == "Be terse"

    home = client.get(f"/api/v2/agents/{agent_id}/home")
    assert home.status_code == 200
    assert home.json()["agent"]["id"] == agent_id
    assert home.json()["capabilities"]["tools"]

    assert client.post(f"/api/v2/agents/{agent_id}/archive").status_code == 200
    assert client.get("/api/v2/agents").json()["agents"] == []
    assert client.get("/api/v2/agents?include_archived=true").json()["agents"]
    assert client.post(f"/api/v2/agents/{agent_id}/restore").status_code == 200

    assert client.delete(f"/api/v2/agents/{agent_id}").json()["deleted"] is True
    assert client.get(f"/api/v2/agents/{agent_id}").status_code == 404


def test_group_routing_hidden_sections_and_side_question_routes(client) -> None:
    first = client.post("/api/v2/agents", json=_payload("route-first")).json()["agent"]
    second = client.post("/api/v2/agents", json=_payload("route-second")).json()["agent"]
    group = client.post(
        "/api/v2/groups",
        json={
            "kind": "channel",
            "name": "Routing API",
            "lead_agent_id": first["id"],
            "members": [first["id"], second["id"]],
        },
    ).json()["group"]

    routed = client.post(f"/api/v2/groups/{group['id']}/route", json={"agent_id": second["id"]})
    assert routed.status_code == 200
    assert routed.json()["route"]["agent_id"] == second["id"]

    sent = client.post(
        f"/api/v2/groups/{group['id']}/messages",
        json={"text": "Hello", "operation_id": "api-op"},
    )
    assert sent.status_code == 201
    duplicate = client.post(
        f"/api/v2/groups/{group['id']}/messages",
        json={"text": "Hello", "operation_id": "api-op"},
    )
    assert duplicate.json()["message"]["id"] == sent.json()["message"]["id"]

    dispatched = client.post(
        f"/api/v2/groups/{group['id']}/dispatch",
        json={"text": "Check the build", "agent_id": second["id"], "operation_id": "dispatch-api"},
    )
    assert dispatched.status_code == 201
    assert dispatched.json()["task"]["agent"]["id"] == second["id"]
    assert dispatched.json()["task"]["metadata"]["channel"] is True

    assert client.post(f"/api/v2/groups/{group['id']}/stop").json()["group"]["status"] == "paused"
    assert client.post(f"/api/v2/groups/{group['id']}/resume").json()["group"]["status"] == "active"
    assert (
        client.post(f"/api/v2/groups/{group['id']}/archive").json()["group"]["status"] == "archived"
    )
    assert (
        client.post(f"/api/v2/groups/{group['id']}/restore").json()["group"]["status"] == "active"
    )

    client.post(
        f"/api/v2/groups/{group['id']}/read",
        json={"member_id": second["id"], "last_message_id": sent.json()["message"]["id"]},
    )
    reads = client.get(f"/api/v2/groups/{group['id']}/reads").json()["positions"]
    assert any(item["member_id"] == second["id"] for item in reads)

    section = client.post("/api/v2/agent-sections", json={"name": "Research"}).json()["section"]
    assigned = client.post(
        f"/api/v2/agents/{first['id']}/section", json={"section_id": section["id"]}
    )
    assert assigned.json()["agent"]["section_id"] == section["id"]

    assert client.post(f"/api/v2/agents/{second['id']}/hide").status_code == 200
    names = [item["id"] for item in client.get("/api/v2/agents").json()["agents"]]
    assert second["id"] not in names
    assert client.get("/api/v2/agents-hidden").json()["agents"]
    assert client.post(f"/api/v2/agents/{second['id']}/unhide").status_code == 200

    side = client.post(
        f"/api/v2/agents/{first['id']}/side-questions",
        json={"question": "Ready?"},
    )
    assert side.status_code == 200
    assert side.json()["answer"]


def test_vault_routes_never_return_the_password(client) -> None:
    created = client.post(
        "/api/vault/items",
        json={
            "kind": "login",
            "label": "Work",
            "site": "https://example.com",
            "username": "ada",
            "password": "never-return-this",
        },
    )
    assert created.status_code == 201
    item = created.json()["item"]
    assert "password" not in item
    listed = client.get("/api/vault/items").json()["items"]
    assert listed[0]["username"] == "ada"
    assert "password" not in listed[0]
    updated = client.patch(f"/api/vault/items/{item['id']}", json={"username": "ada2"})
    assert updated.json()["item"]["username"] == "ada2"

    card = client.post(
        "/api/vault/items",
        json={
            "kind": "card",
            "label": "Work card",
            "name_on_card": "Ada",
            "number": "4242424242424242",
            "expiry_month": "12",
            "expiry_year": "2030",
            "security_code": "123",
        },
    ).json()["item"]
    assert "number" not in card and "security_code" not in card
    assert card["last4"] == "4242"
    assert card["brand"] == "visa"
    cards = client.get("/api/vault/items?kind=card").json()["items"]
    assert cards[0]["last4"] == "4242"
    assert "number" not in cards[0]

    assert client.delete(f"/api/vault/items/{item['id']}").json()["deleted"] is True


def test_provider_accounts_and_merged_model_catalog(client) -> None:
    created = client.post(
        "/api/v2/provider-accounts",
        json={
            "provider": "openai",
            "label": "Gateway",
            "base_url": "https://api.example.com/v1",
            "api_key": "secret-key",
            "models": ["gpt-one"],
            "default_model": "gpt-one",
            "env": {"CUSTOM_FLAG": "1"},
        },
    )
    assert created.status_code == 201
    account = created.json()["account"]
    assert "api_key" not in account
    assert account["has_key"] is True
    assert account["env"] == {"CUSTOM_FLAG": "1"}
    assert account["config_dir"]

    listed = client.get("/api/v2/provider-accounts?provider=openai").json()["accounts"]
    assert [item["id"] for item in listed] == [account["id"]]
    catalog = client.get("/api/v2/models?provider=openai").json()
    assert any(
        item["id"] == "gpt-one" and item.get("account_id") == account["id"]
        for item in catalog["models"]
    )
    assert client.delete(f"/api/v2/provider-accounts/{account['id']}").json()["deleted"] is True


def test_duplicate_agent_name_is_a_conflict(client) -> None:
    assert client.post("/api/v2/agents", json=_payload()).status_code == 201
    duplicate = client.post("/api/v2/agents", json=_payload())
    assert duplicate.status_code == 409


def test_thread_chat_and_stop_routes(client) -> None:
    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]

    thread = client.post(f"/api/v2/agents/{agent_id}/threads", json={"title": ""})
    assert thread.status_code == 201
    thread_id = thread.json()["thread"]["id"]

    sent = client.post(f"/api/v2/threads/{thread_id}/messages?wait=true", json={"text": "hello"})
    assert sent.status_code == 202
    body = sent.json()
    assert body["run"]["status"] == "completed"
    assert [message["role"] for message in body["messages"]] == ["user", "assistant"]
    assert body["messages"][1]["content"] == "fake answer"

    messages = client.get(f"/api/v2/threads/{thread_id}/messages").json()
    assert messages["thread"]["id"] == thread_id
    assert len(messages["messages"]) == 2

    runs = client.get(f"/api/v2/agents/{agent_id}/runs").json()["runs"]
    assert runs and runs[0]["status"] == "completed"

    stopped = client.post(f"/api/v2/runs/{body['run']['id']}/stop")
    assert stopped.status_code == 200
    assert stopped.json()["run"]["status"] in ("completed", "cancelled")


def test_agent_message_route_creates_a_thread(client) -> None:
    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]
    sent = client.post(f"/api/v2/agents/{agent_id}/messages?wait=true", json={"text": "first"})
    assert sent.status_code == 202
    thread_id = sent.json()["thread"]["id"]
    assert client.get(f"/api/v2/agents/{agent_id}/threads").json()["threads"][0]["id"] == thread_id


def test_agent_chat_ignores_task_threads_and_reports_last_message(client) -> None:
    from palimind.agent_os.domain.models import ThreadKind
    from palimind.agent_os.store import threads as thread_store

    agent_id = client.post("/api/v2/agents", json=_payload("one-chat")).json()["agent"]["id"]
    first = client.post(f"/api/v2/agents/{agent_id}/messages?wait=true", json={"text": "first"})
    assert first.status_code == 202
    chat_thread_id = first.json()["thread"]["id"]

    # A scheduled task creates its own thread. It must not take over chat.
    task_thread = thread_store.create_thread(agent_id, kind=ThreadKind.TASK, title="nightly")
    assert task_thread.id != chat_thread_id

    second = client.post(f"/api/v2/agents/{agent_id}/messages?wait=true", json={"text": "second"})
    assert second.status_code == 202
    assert second.json()["thread"]["id"] == chat_thread_id

    summary = client.get(f"/api/v2/agents/{agent_id}").json()["agent"]
    assert summary["chat_thread_id"] == chat_thread_id
    assert summary["thread_id"] == chat_thread_id
    assert summary["last_message"]["text"] == "fake answer"


def test_control_room_reviews_and_agent_home_routes(client) -> None:
    from palimind.agent_os.domain.models import RunStatus
    from palimind.agent_os.engine.tools import evaluate
    from palimind.agent_os.services import reviews as review_service
    from palimind.agent_os.services.agents import get_agent
    from palimind.agent_os.store import runs as run_store
    from palimind.agent_os.store import threads as thread_store
    from palimind.agents.tools.base import Tool, ToolContext, ToolResult

    class ShellTool(Tool):
        name = "shell"
        description = "Run a command"
        permissions = ("shell",)
        timeout_s = 5

        async def run(self, ctx: ToolContext, command: str = "") -> ToolResult:
            return ToolResult(ok=True, output="ok")

    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]
    thread = thread_store.create_thread(agent_id, title="Review thread")
    run = run_store.create_run(agent_id, thread_id=thread.id, input="do the thing")
    run_store.start_run(run.id)
    agent = get_agent(agent_id)
    review = review_service.create_approval(
        agent,
        run,
        thread,
        tool="shell",
        arguments={"command": "echo hi"},
        decision=evaluate(agent, ShellTool(), {"command": "echo hi"}),
    )

    room = client.get("/api/v2/control-room")
    assert room.status_code == 200
    body = room.json()
    assert body["counts"]["needs_you"] == 1
    assert body["needs_you"][0]["id"] == review.id
    assert body["working"][0]["run_id"] == run.id

    inbox = client.get("/api/v2/inbox")
    assert inbox.json()["reviews"][0]["id"] == review.id

    approved = client.post(f"/api/v2/reviews/{review.id}/approve", json={"scope": "once"})
    assert approved.status_code == 200
    assert approved.json()["review"]["status"] == "approved"
    assert client.get("/api/v2/control-room").json()["counts"]["needs_you"] == 0

    run_store.finish_run(run.id, status=RunStatus.COMPLETED, output="A short result")
    home = client.get(f"/api/v2/agents/{agent_id}/home").json()
    assert home["outcomes"][0]["run_id"] == run.id
    assert home["outcomes"][0]["summary"] == "A short result"
    assert home["workspace"]["root"]


def test_question_answer_route(client) -> None:
    from palimind.agent_os.domain.models import ReviewKind
    from palimind.agent_os.services import reviews as review_service
    from palimind.agent_os.store import reviews as review_store
    from palimind.agent_os.store import runs as run_store
    from palimind.agent_os.store import threads as thread_store

    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]
    thread = thread_store.create_thread(agent_id)
    run = run_store.create_run(agent_id, thread_id=thread.id, input="ask")
    from palimind.agent_os.services.agents import get_agent

    review = review_service.create_question(
        get_agent(agent_id), run, thread, question="Which folder?", options=["papers", "notes"]
    )
    assert review.kind is ReviewKind.QUESTION
    answered = client.post(f"/api/v2/reviews/{review.id}/answer", json={"answer": "papers"})
    assert answered.status_code == 200
    assert answered.json()["review"]["status"] == "approved"
    assert review_store.get_review(review.id).decision == "papers"


def test_work_graph_routes_run_and_review(client) -> None:
    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]

    goal = client.post(
        f"/api/v2/agents/{agent_id}/goals",
        json={"title": "Weekly brief", "intent": "Stay current"},
    )
    assert goal.status_code == 201
    goal_id = goal.json()["goal"]["id"]
    assert client.get(f"/api/v2/agents/{agent_id}/goals").json()["goals"][0]["id"] == goal_id

    task = client.post(
        f"/api/v2/agents/{agent_id}/tasks",
        json={"title": "Draft brief", "brief": "Write it", "goal_id": goal_id},
    )
    assert task.status_code == 201
    task_id = task.json()["task"]["id"]
    assert client.get(f"/api/v2/tasks/{task_id}").json()["task"]["status"] == "backlog"
    assert client.get("/api/v2/work").json()["tasks"][0]["id"] == task_id

    queued = client.patch(f"/api/v2/tasks/{task_id}", json={"status": "queued"})
    assert queued.json()["task"]["status"] == "queued"

    ran = client.post(f"/api/v2/tasks/{task_id}/run?wait=true")
    assert ran.status_code == 202
    body = ran.json()
    assert body["task"]["status"] == "review"
    assert body["run"]["status"] == "completed"
    assert body["messages"][-1]["content"] == "fake answer"
    assert client.get(f"/api/v2/goals/{goal_id}").json()["goal"]["progress"] == 80

    room = client.get("/api/v2/control-room").json()
    review = next(item for item in room["needs_you"] if item["kind"] == "outcome")
    assert review["evidence"]["task_id"] == task_id

    approved = client.post(
        f"/api/v2/reviews/{review['id']}/approve",
        json={"scope": "once", "preference": "Always use APA citations."},
    )
    assert approved.status_code == 200
    assert approved.json()["review"]["status"] == "approved"
    assert client.get(f"/api/v2/goals/{goal_id}").json()["goal"]["progress"] == 100

    home = client.get(f"/api/v2/agents/{agent_id}/home").json()
    assert home["goals"][0]["id"] == goal_id
    assert home["memory"][0]["content"] == "Always use APA citations."
    assert home["outcomes"][0]["run_id"] == body["run"]["id"]


def test_task_changes_creates_a_revision_task(client) -> None:
    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]
    task = client.post(
        f"/api/v2/agents/{agent_id}/tasks", json={"title": "Draft", "brief": "Write"}
    ).json()["task"]
    ran = client.post(f"/api/v2/tasks/{task['id']}/run?wait=true").json()
    review = next(
        item
        for item in client.get("/api/v2/control-room").json()["needs_you"]
        if item["kind"] == "outcome"
    )
    changed = client.post(
        f"/api/v2/reviews/{review['id']}/changes",
        json={"decision": "Make it shorter."},
    )
    assert changed.status_code == 200
    tasks = client.get(f"/api/v2/agents/{agent_id}/tasks").json()["tasks"]
    revision = next(item for item in tasks if item["metadata"].get("redo_of") == task["id"])
    assert revision["title"].startswith("Revise:")
    assert ran["task"]["id"] == task["id"]


def test_goal_lifecycle_routes(client) -> None:
    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]
    goal_id = client.post(f"/api/v2/agents/{agent_id}/goals", json={"title": "Lifecycle"}).json()[
        "goal"
    ]["id"]

    assert client.post(f"/api/v2/goals/{goal_id}/pause").json()["goal"]["status"] == "paused"
    assert client.post(f"/api/v2/goals/{goal_id}/resume").json()["goal"]["status"] == "active"
    assert client.post(f"/api/v2/goals/{goal_id}/complete").json()["goal"]["status"] == "completed"
    assert client.delete(f"/api/v2/goals/{goal_id}").json()["deleted"] is True


def test_policy_settings_usage_and_audit_routes(client) -> None:
    from palimind.agent_os.domain.policy import evaluate_action
    from palimind.agent_os.services import policy as policy_service
    from palimind.agent_os.services.agents import get_agent

    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]

    settings = client.get(f"/api/v2/agents/{agent_id}/settings")
    assert settings.status_code == 200
    assert settings.json()["policy"]["matrix"]
    assert settings.json()["usage"]["period"] == "today"

    updated = client.patch(
        f"/api/v2/agents/{agent_id}/policy",
        json={
            "autonomy": "act",
            "budgets": {"cost": 1.5, "runs_per_day": 10},
            "matrix": [
                {"action_class": "exec_local", "decision": "block"},
                {"action_class": "write_local", "decision": "allow"},
            ],
        },
    )
    assert updated.status_code == 200
    matrix = {row["action_class"]: row["decision"] for row in updated.json()["matrix"]}
    assert matrix["exec_local"] == "block"
    assert matrix["write_local"] == "allow"
    assert updated.json()["budgets"]["cost"] == 1.5

    rule = client.post(
        f"/api/v2/agents/{agent_id}/policy/rules",
        json={"action_class": "network_read", "decision": "block", "scope": "agent"},
    )
    assert rule.status_code == 201
    assert client.get(f"/api/v2/agents/{agent_id}/policy/rules").json()["rules"]

    agent = get_agent(agent_id)
    decision = evaluate_action(
        permissions=("shell",),
        requires_approval=False,
        rules=policy_service.rules_for_agent(agent),
        autonomy="ask",
        tool_name="shell",
        args={"command": "ls"},
    )
    policy_service.audit_decision(
        agent,
        run_id="run_1",
        task_id="",
        tool="shell",
        arguments={"command": "ls"},
        decision=decision,
        user_decision="blocked",
    )
    audit = client.get(f"/api/v2/agents/{agent_id}/audit")
    assert audit.status_code == 200
    assert audit.json()["audit"][0]["tool"] == "shell"
    assert client.get(f"/api/v2/agents/{agent_id}/usage").json()["budgets"]["cost"] == 1.5


def test_review_approval_accepts_edited_args(client) -> None:
    from palimind.agent_os.engine.tools import evaluate
    from palimind.agent_os.services import reviews as review_service
    from palimind.agent_os.services.agents import get_agent
    from palimind.agent_os.store import runs as run_store
    from palimind.agent_os.store import threads as thread_store
    from palimind.agents.tools.base import Tool

    class ShellTool(Tool):
        name = "shell"
        description = "Run"
        permissions = ("shell",)
        timeout_s = 5

        async def run(self, ctx, command: str = ""):
            from palimind.agents.tools.base import ToolResult

            return ToolResult(ok=True, output=command)

    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]
    agent = get_agent(agent_id)
    thread = thread_store.create_thread(agent_id)
    run = run_store.create_run(agent_id, thread_id=thread.id, input="x")
    review = review_service.create_approval(
        agent,
        run,
        thread,
        tool="shell",
        arguments={"command": "echo old"},
        decision=evaluate(agent, ShellTool(), {"command": "echo old"}),
    )
    approved = client.post(
        f"/api/v2/reviews/{review.id}/approve",
        json={"scope": "task", "args": {"command": "echo new"}},
    )
    assert approved.status_code == 200
    body = approved.json()["review"]
    assert body["decision"] == "allow:task"
    assert body["evidence"]["edited_args"]["command"] == "echo new"


def test_trigger_routes_and_daemon_status(client) -> None:
    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]
    trigger = client.post(
        f"/api/v2/agents/{agent_id}/triggers",
        json={
            "kind": "schedule",
            "schedule": "0 9 * * 1",
            "template": "Weekly brief",
            "filter": {"auto_run": False},
        },
    )
    assert trigger.status_code == 201
    body = trigger.json()["trigger"]
    trigger_id = body["id"]
    assert body["next_fire_at"]
    assert body["schedule_label"].startswith("cron")

    listed = client.get(f"/api/v2/agents/{agent_id}/triggers").json()
    assert listed["triggers"][0]["id"] == trigger_id
    assert client.get("/api/v2/triggers/upcoming").json()["triggers"]

    patched = client.patch(f"/api/v2/triggers/{trigger_id}", json={"template": "Updated brief"})
    assert patched.json()["trigger"]["template"] == "Updated brief"

    assert (
        client.post(f"/api/v2/triggers/{trigger_id}/disable").json()["trigger"]["enabled"] is False
    )
    assert client.post(f"/api/v2/triggers/{trigger_id}/enable").json()["trigger"]["enabled"] is True

    ran = client.post(f"/api/v2/triggers/{trigger_id}/run")
    assert ran.status_code == 202
    assert ran.json()["task"]["metadata"]["trigger_id"] == trigger_id

    history = client.get(f"/api/v2/triggers/{trigger_id}/history")
    assert history.status_code == 200
    assert history.json()["fires"]

    daemon = client.get("/api/v2/daemon/status")
    assert daemon.status_code == 200
    assert "daemon" in daemon.json() and "engine" in daemon.json()

    assert client.delete(f"/api/v2/triggers/{trigger_id}").json()["deleted"] is True


def test_event_emit_route_fires_event_triggers(client) -> None:
    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]
    client.post(
        f"/api/v2/agents/{agent_id}/triggers",
        json={
            "kind": "event",
            "template": "Event work",
            "filter": {"auto_run": False, "event_type": "custom.ping"},
        },
    )
    fired = client.post(
        "/api/v2/events/emit",
        json={"event_type": "custom.ping", "event_id": "evt-api-1", "payload": {"x": 1}},
    )
    assert fired.status_code == 200
    assert fired.json()["tasks"][0]["metadata"]["trigger_origin"] == "event"


def test_desk_and_teach_routes(client, tmp_path, monkeypatch) -> None:
    from palimind.agents import skills as skills_store

    monkeypatch.setattr(skills_store, "SKILLS_DIR", tmp_path / "skills")
    agent_id = client.post("/api/v2/agents", json=_payload()).json()["agent"]["id"]

    desk = client.get(f"/api/v2/agents/{agent_id}/desk")
    assert desk.status_code == 200
    assert desk.json()["state"]["state"] == "idle"

    session = client.post(f"/api/v2/agents/{agent_id}/teach/start", json={"title": "Check status"})
    assert session.status_code == 201
    session_id = session.json()["session"]["id"]

    for action in (
        {
            "kind": "browser",
            "action": "navigate",
            "target": "https://example.com",
            "args": {"tool": "browser_navigate", "url": "https://example.com"},
        },
        {
            "kind": "browser",
            "action": "click",
            "target": "Sign in",
            "args": {"tool": "browser_click", "text": "Sign in"},
        },
        {
            "kind": "browser",
            "action": "click",
            "target": "Continue",
            "args": {"tool": "browser_click", "text": "Continue"},
        },
    ):
        created = client.post(f"/api/v2/agents/{agent_id}/desk/actions", json=action)
        assert created.status_code == 201

    actions = client.get(f"/api/v2/agents/{agent_id}/desk/actions").json()["actions"]
    assert len(actions) == 3

    stopped = client.post(f"/api/v2/teach/{session_id}/stop")
    assert stopped.status_code == 200
    assert stopped.json()["session"]["status"] == "draft"
    assert len(stopped.json()["session"]["draft"]["steps"]) == 3

    dry = client.post(f"/api/v2/teach/{session_id}/dry-run")
    assert dry.status_code == 200
    assert len(dry.json()["steps"]) == 3

    replay = client.post(f"/api/v2/teach/{session_id}/replay", json={"dry_run": True})
    assert replay.status_code == 200
    assert replay.json()["status"] == "completed"

    saved = client.post(f"/api/v2/teach/{session_id}/save")
    assert saved.status_code == 200
    assert saved.json()["skill"]["id"].startswith("taught-")
    assert client.get(f"/api/v2/teach/{session_id}").json()["session"]["status"] == "saved"

    assert (
        client.post(f"/api/v2/agents/{agent_id}/desk/takeover").json()["state"]["takeover"]
        == "user"
    )
    assert (
        client.post(f"/api/v2/agents/{agent_id}/desk/release").json()["state"]["takeover"]
        == "agent"
    )
    assert client.post(f"/api/v2/agents/{agent_id}/desk/stop").json()["state"]["state"] == "stopped"


def test_group_timeline_handoff_and_memory_routes(client) -> None:
    first = client.post("/api/v2/agents", json=_payload("group-first")).json()["agent"]["id"]
    second = client.post("/api/v2/agents", json=_payload("group-second")).json()["agent"]["id"]

    group = client.post(
        "/api/v2/groups",
        json={
            "kind": "team",
            "name": "Launch",
            "purpose": "Ship",
            "lead_agent_id": first,
            "members": [first, second],
        },
    )
    assert group.status_code == 201
    group_id = group.json()["group"]["id"]
    assert client.get("/api/v2/groups").json()["groups"][0]["id"] == group_id

    message = client.post(f"/api/v2/groups/{group_id}/messages", json={"text": "Kickoff"})
    assert message.status_code == 201
    assert (
        client.get(f"/api/v2/groups/{group_id}/messages").json()["messages"][0]["content"]
        == "Kickoff"
    )

    task = client.post(
        f"/api/v2/groups/{group_id}/tasks",
        json={"title": "Draft", "brief": "Write", "agent_id": second},
    )
    assert task.status_code == 201
    task_id = task.json()["task"]["id"]
    assigned = client.post(
        f"/api/v2/groups/{group_id}/tasks/{task_id}/assign", json={"agent_id": first}
    )
    assert assigned.json()["task"]["agent"]["id"] == first

    parent = client.post(
        f"/api/v2/agents/{first}/tasks", json={"title": "Research", "group_id": group_id}
    ).json()["task"]
    handoff = client.post(
        f"/api/v2/tasks/{parent['id']}/handoff",
        json={"agent_id": second, "group_id": group_id, "brief": "Continue"},
    )
    assert handoff.status_code == 201
    child = handoff.json()["child"]
    assert child["parent_task_id"] == parent["id"]
    assert child["agent"]["id"] == second
    assert any(
        item["kind"] == "task"
        for item in client.get(f"/api/v2/groups/{group_id}/timeline").json()["items"]
    )

    memory = client.post(
        f"/api/v2/agents/{first}/memory",
        json={"content": "Prefers short briefs.", "type": "preference"},
    )
    assert memory.status_code == 201
    memory_id = memory.json()["memory"]["id"]
    assert (
        client.get(f"/api/v2/agents/{first}/memory").json()["memory"][0]["content"]
        == "Prefers short briefs."
    )
    assert (
        client.patch(
            f"/api/v2/memory/{memory_id}", json={"content": "Prefers concise briefs."}
        ).status_code
        == 200
    )

    pending = client.post(
        f"/api/v2/agents/{first}/memory",
        json={"content": "Use APA citations.", "type": "preference", "status": "pending"},
    ).json()["memory"]
    assert client.get(f"/api/v2/agents/{first}/memory").json()["learning"][0]["id"] == pending["id"]
    assert (
        client.post(f"/api/v2/memory/{pending['id']}/confirm").json()["memory"]["status"]
        == "confirmed"
    )
    assert client.get(f"/api/v2/agents/{first}/memory").json()["learning"] == []

    settings = client.get(f"/api/v2/agents/{first}/settings").json()
    assert settings["memory"]


def test_sse_feed_replays_after_last_event_id(client) -> None:
    first = events.publish_sync("agent.created", {"agent_id": "one"})
    second = events.publish_sync("agent.updated", {"agent_id": "two"})
    assert first["event_id"] < second["event_id"]

    response = client.get(
        "/api/v2/events?once=true",
        headers={"Last-Event-ID": str(first["event_id"])},
    )
    assert response.status_code == 200
    assert "agent.updated" in response.text
    assert "agent.created" not in response.text


def test_legacy_import_is_dry_run_by_default(client, monkeypatch) -> None:
    from palimind.agent_os.compat import legacy_import
    from palimind.agents.catalog import AgentDefinition

    legacy = AgentDefinition.new("legacy-one", display_name="Legacy One")
    legacy.system_prompt = "Be careful"
    legacy.provider = "fake"
    legacy.model = "fake-large"
    monkeypatch.setattr(legacy_import, "legacy_agents", lambda: [legacy])

    dry = client.post("/api/v2/agents/import-legacy", json={"dry_run": True})
    assert dry.status_code == 200
    assert dry.json()["counts"]["agents_created"] == 1
    assert client.get("/api/v2/agents").json()["agents"] == []

    committed = client.post("/api/v2/agents/import-legacy", json={"dry_run": False})
    assert committed.status_code == 200
    assert committed.json()["counts"]["agents_created"] == 1
    agents = client.get("/api/v2/agents").json()["agents"]
    assert [agent["name"] for agent in agents] == ["legacy-one"]
    assert agents[0]["charter"]["instructions"] == "Be careful"

    again = client.post("/api/v2/agents/import-legacy", json={"dry_run": False})
    assert again.json()["counts"]["agents_skipped"] == 1
    compat = client.get("/api/v2/compat/status").json()
    assert compat["flags"]["v2"] is True
    assert "agent" in compat["by_source"]
