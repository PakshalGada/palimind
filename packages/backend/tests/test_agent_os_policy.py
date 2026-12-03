"""Phase 4 contracts: policy evaluation, audit and budgets."""

from __future__ import annotations

from pathlib import Path

import pytest

from palimind.agent_os.domain.models import PolicyAction, PolicyDecision
from palimind.agent_os.domain.policy import evaluate_action
from palimind.agent_os.services import agents as agent_service
from palimind.agent_os.services import policy as policy_service
from palimind.agent_os.services import usage as usage_service
from palimind.agent_os.store import policy as policy_store
from palimind.agent_os.store import runs as run_store
from palimind.agent_os.store import schema as schema_store
from palimind.storage import state_store


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PALIMIND_STATE_DB", str(tmp_path / "state.db"))
    monkeypatch.setenv("PALIMIND_HOME", str(tmp_path / "home"))
    state_store._initialised.clear()
    schema_store.reset_for_tests()
    yield
    schema_store.reset_for_tests()
    state_store._initialised.clear()


def _agent(name: str = "alpha", **policy):
    return agent_service.create_agent(
        {
            "name": name,
            "model": {"provider": "fake", "model": "fake"},
            "capabilities": {"tool_packs": ["custom"], "tools": []},
            "policy": policy,
        }
    )


def _eval(perms, args, *, autonomy="ask", rules=None, tool="shell", workspace=None, allow=None):
    return evaluate_action(
        permissions=perms,
        requires_approval=False,
        rules=rules or [],
        autonomy=autonomy,
        tool_name=tool,
        args=args,
        workspace=workspace,
        allow_actions=allow,
    )


def test_hard_blocks_win_over_rules(tmp_path: Path) -> None:
    allow_all = [{"action_class": "exec_local", "decision": "allow", "scope": "agent"}]
    assert _eval(("shell",), {"command": "rm -rf /"}, rules=allow_all).decision is PolicyDecision.BLOCK
    assert _eval(("fs-write",), {"path": "/etc/passwd"}, tool="write_file").decision is PolicyDecision.BLOCK
    assert (
        _eval(
            ("fs-write",),
            {"path": str(tmp_path / ".." / "outside.txt")},
            tool="write_file",
            workspace=tmp_path,
        ).decision
        is PolicyDecision.BLOCK
    )
    assert _eval(("fs-write",), {"path": str(tmp_path / "ok.txt")}, tool="write_file", workspace=tmp_path).decision is PolicyDecision.ASK


def test_rules_scope_and_autonomy() -> None:
    blocked = [{"action_class": "exec_local", "decision": "block", "scope": "agent"}]
    assert _eval(("shell",), {"command": "ls"}, rules=blocked).decision is PolicyDecision.BLOCK

    allowed = [{"action_class": "exec_local", "decision": "allow", "scope": "agent"}]
    assert _eval(("shell",), {"command": "ls"}, rules=allowed).decision is PolicyDecision.ALLOW
    assert _eval(("shell",), {"command": "ls"}, autonomy="act").decision is PolicyDecision.ALLOW
    assert not _eval(("shell",), {"command": "ls"}, autonomy="off").allowed
    assert _eval(("shell",), {"command": "ls"}, allow={"exec_local"}).allowed


def test_send_and_delete_defaults() -> None:
    send = _eval(("secrets",), {"to": ["a@example.com"]}, tool="send_email")
    assert send.action_class is PolicyAction.EXTERNAL_SEND
    assert send.decision is PolicyDecision.ASK
    delete = _eval(("fs-write",), {"path": "/tmp/x"}, tool="delete_file")
    assert delete.decision is PolicyDecision.BLOCK


def test_matrix_roundtrip_and_audit() -> None:
    agent = _agent()
    matrix = policy_service.matrix(agent)
    assert len(matrix) == len(PolicyAction)
    assert any(row["action_class"] == "exec_local" and row["decision"] == "ask" for row in matrix)

    updated = policy_service.set_matrix(
        agent,
        [{"action_class": "exec_local", "decision": "block"}, {"action_class": "write_local", "decision": "allow"}],
    )
    assert any(row["action_class"] == "exec_local" and row["decision"] == "block" for row in policy_service.matrix(updated))
    assert any(
        rule.get("action_class") == "write_local" and rule.get("decision") == "allow"
        for rule in updated.policy.rules
    )

    decision = evaluate_action(
        permissions=("shell",),
        requires_approval=False,
        rules=policy_service.rules_for_agent(updated),
        autonomy="ask",
        tool_name="shell",
        args={"command": "ls"},
    )
    policy_service.audit_decision(
        updated,
        run_id="run_1",
        task_id="task_1",
        tool="shell",
        arguments={"command": "ls"},
        decision=decision,
        user_decision="blocked",
    )
    audit = policy_store.list_audit(updated.id)
    assert audit and audit[0]["decision"] == decision.decision.value
    assert audit[0]["args_digest"].startswith("sha256:")


def test_budget_checks_and_usage_summary() -> None:
    agent = _agent(budgets={"runs_per_day": 1, "cost": 0.01, "tokens": 100})
    start = usage_service.run_start_check(agent)
    assert start["decision"] == "allow"

    run = run_store.create_run(agent.id, input="first")
    run_store.finish_run(run.id, status="completed", output="done")
    run.usage = {"prompt_tokens": 40, "completion_tokens": 20, "cost": 0.02}
    run_store.update_run(run)

    blocked = usage_service.run_start_check(agent)
    assert blocked["decision"] == "block"
    assert "runs today" in blocked["reason"] or "dollars" in blocked["reason"] or "tokens" in blocked["reason"]

    progress = usage_service.run_progress_check(agent, run, 30)
    assert progress["decision"] == "block"
    summary = usage_service.summary(agent)
    assert summary["usage"]["tokens"] == 60
    assert summary["usage"]["runs"] == 1


def test_engine_stops_a_run_when_budget_is_exceeded() -> None:
    import asyncio

    from palimind.agent_os.engine.loop import AgentEngine
    from palimind.agent_os.engine.providers.fake import ScriptedProvider
    from palimind.agent_os.services import chat
    from palimind.agents.providers.base import ProviderEvent

    agent = _agent(budgets={"cost": 0.001})
    provider = ScriptedProvider(
        [[ProviderEvent("usage", {"prompt_tokens": 10, "completion_tokens": 10, "cost": 1.0}), ProviderEvent("message", {"text": "hi"})]]
    )
    engine = AgentEngine(provider_factory=lambda _pid: provider)
    result = asyncio.run(chat.send_and_wait(agent.id, "go", engine=engine))
    assert result["run"].status.value == "failed"
    assert "Budget" in result["run"].error
