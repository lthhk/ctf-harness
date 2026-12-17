"""P1 tests: failure memory is diagnostic, the planner only suggests."""
from __future__ import annotations

from ctf_harness.core.failure_memory import FailureMemory, classify_failure
from ctf_harness.core.planner import Planner
from ctf_harness.models.agent import AttemptOutcome
from ctf_harness.models.challenge import ChallengeSpec, FlagSpec, RuntimeSpec
from ctf_harness.models.tool import ToolCall


def _action(**arguments):
    return ToolCall(tool_name="web.request", arguments={"url": "http://target/token", **arguments})


def test_repeat_hint_only_for_identical_feedback():
    memory = FailureMemory(max_repeats=2)
    action = _action()
    assert memory.record(action, AttemptOutcome.accepted, "value 1") is None
    # Same action, new information: no stall hint (T14).
    assert memory.record(action, AttemptOutcome.accepted, "value 2") is None
    assert not memory.same_feedback_repeated(action)
    hint = memory.record(action, AttemptOutcome.accepted, "value 2")
    assert "完全相同" in hint
    # A counter that changes is new information, not a repeated feedback.
    other = _action()
    memory.record(other, AttemptOutcome.accepted, "HTTP 200 id=1")
    assert memory.record(other, AttemptOutcome.accepted, "HTTP 200 id=2") is None
    assert "完全相同" in memory.record(other, AttemptOutcome.accepted, "HTTP 200 id=2")


def test_same_action_different_feedback_never_repeats_hint():
    memory = FailureMemory(max_repeats=2)
    action = _action()
    for i in range(6):
        assert memory.record(action, AttemptOutcome.accepted, f"page {i}") is None


def test_failure_category_hint_is_offered_once():
    memory = FailureMemory(max_repeats=2)
    action = _action()
    hint = memory.record(action, AttemptOutcome.tool_misuse, "Incorrect username or password")
    assert "登录失败" in hint
    assert memory.record(action, AttemptOutcome.tool_misuse, "Incorrect username or password") == hint
    assert len(memory.render()) == 1
    assert classify_failure(AttemptOutcome.accepted, "HTTP 404") == "not_found"
    assert classify_failure(AttemptOutcome.accepted, "all good") == ""


def test_memory_is_bounded():
    memory = FailureMemory(max_repeats=2)
    action = _action()
    for i in range(50):
        memory.record(action, AttemptOutcome.accepted, f"page {i}")
    assert len(memory.observations[memory.signature(action)]) == 2


def test_planner_builds_web_phases():
    spec = ChallengeSpec(
        challenge_id="x",
        title="X",
        category_hints=["web"],
        runtime=RuntimeSpec(kind="service", profile="web-basic", network_profile="authorized_remote"),
        flag=FlagSpec(format_regex=r"FLAG\{[^}]+\}", validator_ref="format:x"),
    )
    plan = Planner().build(spec)
    assert [step.name for step in plan.steps] == ["recon", "auth", "enumerate", "exploit", "extract"]
