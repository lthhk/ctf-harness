"""W6 progress policy and W3 observation contract.

Covers the plan's regression cases T07, T18, T19, T20 and T21:
  * an identical action with an identical result is stopped as a stall;
  * a first negative result is new information, HTTP 200 is not progress;
  * a legitimate wait and a changed environment are not misjudged;
  * rewriting notes never refreshes progress;
  * artifact references survive projection, preview and summary as fields.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.core.progress import ProgressTracker
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.run import RunStatus, StopCode
from ctf_harness.models.tool import ToolCall
from ctf_harness.verify.flag_validator import LocalFlagValidator

FLAG = "flag{known_to_the_test}"


@pytest.fixture
def challenge(tmp_path):
    root = tmp_path / "chall"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "a.txt").write_text("x", encoding="utf-8")
    (root / "description.md").write_text("find the flag", encoding="utf-8")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: prog\ntitle: Prog\n"
        "description: description.md\nattachments: [attachments/a.txt]\n"
        "runtime: {kind: static, profile: base, network_profile: offline}\n"
        "flag: {format_regex: '^flag\\{[^}]+\\}$', validator_ref: 'local:prog'}\n",
        encoding="utf-8",
    )
    import hashlib
    salt = "unit-test-salt"
    validators = tmp_path / "validators"
    validators.mkdir()
    (validators / "registry.yaml").write_text(
        "validators:\n  local:prog: prog.flag.json\n", encoding="utf-8")
    (validators / "prog.flag.json").write_text(json.dumps({
        "salt": salt,
        "digest": hashlib.sha256((salt + FLAG).encode()).hexdigest(),
    }), encoding="utf-8")
    loaded = LocalChallengeAdapter(validators_root=validators).load(root)
    return loaded, validators


def _solve(challenge, actions, max_steps=40):
    loaded, validators = challenge
    client = MockLLMClient()
    client.set_actions(actions)
    return Orchestrator(
        settings=Settings.load(),
        local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=max_steps)


def _events(result, name):
    return [e for e in result.events if e.event_type.value == name]


@pytest.mark.p1
def test_an_identical_action_with_an_identical_result_is_stopped(challenge):
    """T19: the run may not repeat the same request forever."""
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "workspace.read",
         "arguments": {"path": "attachments/a.txt"}} for _ in range(30)
    ])
    assessments = _events(result, "progress.assessed")
    assert assessments, "every execution must record a progress assessment"
    unchanged = [a for a in assessments if a.data["state"] == "unchanged"]
    assert len(unchanged) >= 2
    # One hint, one bounded recovery, then the run stops.
    assert len(unchanged) < 10, "the run must not keep repeating"
    assert result.state.status is RunStatus.STOPPED
    assert result.state.stop_code is StopCode.NO_PROGRESS
    assert result.state.budget.tool_calls_used < 12
    # The stall window is recorded: the calls, tokens and the repeated action.
    stopped = _events(result, "run.stopped")
    assert stopped and stopped[0].data["stall_tool_calls"] >= 1
    assert stopped[0].data["stall_model_requests"] > 0
    assert stopped[0].data["action"] == "workspace.read"


@pytest.mark.p1
def test_a_first_negative_result_is_new_information(challenge):
    """T18: a first 404 is information; a 200 with the same body is not."""
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "workspace.read",
         "arguments": {"path": "attachments/missing.txt"}},
        {"kind": "tool_call", "tool_name": "workspace.read",
         "arguments": {"path": "attachments/a.txt"}},
        {"kind": "finish", "status": "abort"},
    ])
    assessments = _events(result, "progress.assessed")
    assert assessments
    assert assessments[0].data["state"] in ("new_information", "unknown")
    assert assessments[0].data["basis"]


@pytest.mark.p1
def test_rewriting_notes_does_not_refresh_progress(challenge):
    """T21: run-state bookkeeping is not task progress."""
    tracker = ProgressTracker()
    action = ToolCall(tool_name="notes.update", arguments={"text": "x"})
    first = tracker.assess(action, [], "saved", "env")
    second = tracker.assess(action, [], "saved", "env")
    assert first.state == "unknown" and second.state == "unknown"
    assert not tracker.should_hint(second)


@pytest.mark.p1
def test_a_changed_environment_counts_as_changed_state():
    """T20: the same request after a real state change is not a stall."""
    tracker = ProgressTracker()
    action = ToolCall(tool_name="workspace.read", arguments={"path": "out.txt"})
    tracker.assess(action, ["artifact://sha256/aaa"], "same", "env-1")
    assessment = tracker.assess(action, ["artifact://sha256/aaa"], "same", "env-2")
    assert assessment.state == "changed_state"
    assert not tracker.should_hint(assessment)


def test_a_one_time_environment_change_does_not_mask_later_repeats():
    """One environment change must not disable the stall rule for ever.

    The old code compared the environment against the whole history, so every
    later repeat of the same action stayed `changed_state` with
    `repeat_count == 1` and the run never stopped.
    """
    tracker = ProgressTracker()
    action = ToolCall(tool_name="web.request", arguments={"url": "http://x/"})
    tracker.assess(action, ["artifact://sha256/aaa"], "same", "env-1")
    second = tracker.assess(action, ["artifact://sha256/aaa"], "same", "env-2")
    third = tracker.assess(action, ["artifact://sha256/aaa"], "same", "env-2")
    fourth = tracker.assess(action, ["artifact://sha256/aaa"], "same", "env-2")
    assert second.state == "changed_state"
    assert third.state == "unchanged" and third.repeat_count == 2
    assert fourth.state == "unchanged" and fourth.repeat_count == 3


def test_an_observation_cycle_is_new_information_not_a_stall():
    """Alternating observations are new information, even for the same action."""
    tracker = ProgressTracker()
    action = ToolCall(tool_name="web.request", arguments={"url": "http://x/"})
    tracker.assess(action, ["artifact://sha256/a"], "a", "env")
    tracker.assess(action, ["artifact://sha256/b"], "b", "env")
    third = tracker.assess(action, ["artifact://sha256/a"], "a", "env")
    assert third.state == "new_information"


def test_a_waiting_result_is_bounded_not_a_stall():
    """T20: polling is allowed, but only within a sample cap."""
    tracker = ProgressTracker(max_awaiting=3)
    action = ToolCall(tool_name="web.request", arguments={"url": "http://x/jobs/1"})
    states = [tracker.assess(action, [], "pending", "env", awaiting_change=True).state
              for _ in range(4)]
    assert states[:3] == ["awaiting_change"] * 3
    assert tracker.awaiting_exhausted(
        tracker.assess(action, [], "pending", "env", awaiting_change=True))


def test_recovery_is_offered_once_and_then_the_run_stops():
    tracker = ProgressTracker(hint_after=2, recovery_after=4)
    action = ToolCall(tool_name="web.request", arguments={"url": "http://x/"})
    assessments = [tracker.assess(action, ["artifact://sha256/aaa"], "same", "env")
                   for _ in range(6)]
    assert tracker.should_hint(assessments[1])
    assert not tracker.should_hint(assessments[2])
    assert tracker.begin_recovery(assessments[3])
    assert not tracker.begin_recovery(assessments[4])
    assert tracker.must_stop(assessments[4])


@pytest.mark.p1
def test_artifact_refs_survive_projection_and_preview():
    """T07: refs travel as fields, not as text that has to be parsed."""
    from ctf_harness.core.context_manager import ContextManager
    from ctf_harness.models.run import RunState

    state = RunState(run_id="R-test")
    ctx = ContextManager(input_budget=50000)
    ctx.assemble(state, {"title": "t", "categories": []}, tools=[])
    ctx.add_tool_exchange(state, ToolCall(tool_name="web.request", arguments={"url": "http://x/"}),
                          "HTTP 200 GET http://x/\n" + "x" * 3000, ["artifact://sha256/deadbeef"])
    projected = ctx.assemble(state, {"title": "t", "categories": []}, tools=[])
    tool_messages = [m for m in projected if m["role"] == "tool"]
    assert tool_messages
    body = tool_messages[0]["content"]
    assert "artifact://sha256/deadbeef" in body
    stored = [m for m in state.context.messages if m.role == "tool"]
    assert stored and stored[0].artifact_refs == ["artifact://sha256/deadbeef"]
