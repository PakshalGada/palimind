"""Domain invariants for the Agent OS models."""

from __future__ import annotations

from palimind.agent_os.domain import ids
from palimind.agent_os.domain.models import (
    Agent,
    AgentStatus,
    Goal,
    GoalStatus,
    Message,
    PolicyAction,
    PolicyDecision,
    PolicyRule,
    Review,
    ReviewKind,
    ReviewStatus,
    Run,
    RunStatus,
    Task,
    TaskOrigin,
    TaskStatus,
    Thread,
    ThreadKind,
    Trigger,
    TriggerKind,
    TriggerTarget,
)


def test_ids_are_prefixed_and_unique() -> None:
    first = ids.agent_id()
    second = ids.agent_id()
    assert first.startswith("ag_")
    assert first != second
    assert ids.is_id(first, "agent")
    assert not ids.is_id(first, "run")
    assert ids.thread_id().startswith("thr_")
    assert ids.run_id().startswith("run_")


def test_agent_roundtrip_keeps_nested_configuration() -> None:
    agent = Agent.new(
        name="research",
        display_name="Research",
        role="Research analyst",
        instructions="Be concise",
        provider="ollama",
        model="qwen3",
        autonomy="ask",
        tool_packs=["research"],
        workspace_dir="/tmp/workspace",
    )
    agent.capabilities.skills = ["weekly-brief"]
    agent.policy.max_concurrent = 3

    restored = Agent.from_dict(agent.to_dict())

    assert restored.id == agent.id
    assert restored.label == "Research"
    assert restored.charter.instructions == "Be concise"
    assert restored.model.model == "qwen3"
    assert restored.capabilities.skills == ["weekly-brief"]
    assert restored.policy.max_concurrent == 3
    assert restored.status is AgentStatus.IDLE


def test_agent_unknown_enums_fall_back_to_safe_defaults() -> None:
    restored = Agent.from_dict(
        {"id": "ag_1", "name": "x", "status": "not-a-status", "policy": {"autonomy": "wild"}}
    )
    assert restored.status is AgentStatus.IDLE
    assert restored.policy.autonomy == "ask"


def test_goal_task_run_review_roundtrip() -> None:
    goal = Goal(id=ids.goal_id(), agent_id="ag_1", title="Weekly brief")
    goal.status = GoalStatus.ACTIVE
    task = Task(id=ids.task_id(), agent_id="ag_1", title="Draft", goal_id=goal.id)
    task.status = TaskStatus.QUEUED
    task.origin = TaskOrigin.TRIGGER
    run = Run(id=ids.run_id(), agent_id="ag_1", task_id=task.id)
    run.status = RunStatus.COMPLETED
    review = Review(id=ids.review_id(), run_id=run.id, kind=ReviewKind.OUTCOME)
    review.status = ReviewStatus.APPROVED

    assert Goal.from_dict(goal.to_dict()).status is GoalStatus.ACTIVE
    assert Task.from_dict(task.to_dict()).origin is TaskOrigin.TRIGGER
    assert Run.from_dict(run.to_dict()).status is RunStatus.COMPLETED
    assert Review.from_dict(review.to_dict()).status is ReviewStatus.APPROVED


def test_thread_message_trigger_and_policy_roundtrip() -> None:
    thread = Thread(id=ids.thread_id(), agent_id="ag_1", kind=ThreadKind.CHAT)
    message = Message(id=ids.message_id(), thread_id=thread.id, content="hello")
    trigger = Trigger(
        id=ids.trigger_id(),
        target_type=TriggerTarget.GOAL,
        target_id="goal_1",
        kind=TriggerKind.SCHEDULE,
        schedule="0 9 * * 1",
    )
    rule = PolicyRule(
        id=ids.policy_id(),
        agent_id="ag_1",
        action_class=PolicyAction.EXEC_LOCAL,
        decision=PolicyDecision.ASK,
    )

    assert Thread.from_dict(thread.to_dict()).kind is ThreadKind.CHAT
    assert Message.from_dict(message.to_dict()).content == "hello"
    assert Trigger.from_dict(trigger.to_dict()).kind is TriggerKind.SCHEDULE
    assert PolicyRule.from_dict(rule.to_dict()).decision is PolicyDecision.ASK
