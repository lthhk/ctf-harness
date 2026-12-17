"""T06, T08, T09, T10, T14: validation semantics of the single loop (design doc §4.1, §10.1)."""
import json
from pathlib import Path

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.core.state import InvalidTransition, is_terminal, transition
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.run import RunStatus, StopCode, VerificationStatus
from ctf_harness.verify.flag_validator import LocalFlagValidator

FLAG = "flag{known_to_the_test}"
FORMAT_REGEX = r"^flag\{[^}]+\}$"


def _salted(candidate: str) -> dict:
    import hashlib
    salt = "unit-test-salt"
    return {"salt": salt, "digest": hashlib.sha256((salt + candidate).encode()).hexdigest()}


def _registry(tmp_path: Path, ref: str) -> Path:
    """A control-side registry that declares a validator ref without any secret."""
    validators = tmp_path / f"validators-{ref.replace(':', '-')}"
    validators.mkdir()
    (validators / "registry.yaml").write_text(f"validators:\n  {ref}: unused\n", encoding="utf-8")
    return validators


@pytest.fixture
def challenge(tmp_path):
    """A local challenge whose expected flag is only stored as a salted digest."""
    root = tmp_path / "chall"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "note.txt").write_text("n = p * q\n", encoding="utf-8")
    (root / "description.md").write_text("find the flag", encoding="utf-8")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: unit\ntitle: Unit\n"
        "description: description.md\nattachments: [attachments/note.txt]\n"
        "runtime: {kind: static, profile: crypto-basic, network_profile: offline}\n"
        f"flag: {{format_regex: '{FORMAT_REGEX}', validator_ref: 'local:unit'}}\n",
        encoding="utf-8",
    )
    validators = tmp_path / "validators"
    validators.mkdir()
    (validators / "registry.yaml").write_text("validators:\n  local:unit: unit.flag.json\n", encoding="utf-8")
    (validators / "unit.flag.json").write_text(json.dumps(_salted(FLAG)), encoding="utf-8")
    loaded = LocalChallengeAdapter(validators_root=validators).load(root)
    return loaded, validators


class CountingValidator(LocalFlagValidator):
    """The independent judge, counting how often it was asked."""

    def __init__(self, validators_root):
        super().__init__(validators_root=validators_root)
        self.asked: list[str] = []

    def validate(self, candidate, *args, **kwargs):
        self.asked.append(candidate)
        return super().validate(candidate, *args, **kwargs)


def _solve(challenge, actions, max_steps=10, orchestrator=None):
    loaded, validators = challenge
    client = MockLLMClient()
    client.set_actions(actions)
    gateway = Gateway(client, {}, retry_delay=0)
    orch = orchestrator or Orchestrator(settings=Settings.load(),
                                        local_validator=LocalFlagValidator(validators_root=validators))
    return orch.solve(loaded, gateway, mock=True, max_steps=max_steps)


def _solve_with_judge(challenge, actions, max_steps=10):
    """Solve with a judge that remembers every question it was asked."""
    loaded, validators = challenge
    client = MockLLMClient()
    client.set_actions(actions)
    gateway = Gateway(client, {}, retry_delay=0)
    judge = CountingValidator(validators_root=validators)
    orch = Orchestrator(settings=Settings.load(), local_validator=judge)
    return orch.solve(loaded, gateway, mock=True, max_steps=max_steps), judge


def _events(result, name):
    return [e for e in result.events if e.event_type.value == name]


def _turn_count(result):
    return len(_events(result, "model.requested"))


def test_accepted_candidate_succeeds_once(challenge):
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "workspace.read", "arguments": {"path": "attachments/note.txt"}},
        {"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": FLAG}},
    ])
    state = result.state
    assert state.status is RunStatus.SUCCEEDED
    assert state.verification_status is VerificationStatus.VERIFIED
    assert state.final_answer == FLAG and state.stop_code is None
    assert len(_events(result, "run.succeeded")) == 1
    assert len(_events(result, "run.finished")) == 1
    assert len(_events(result, "validation.recorded")) == 1
    record = _events(result, "validation.recorded")[0].data
    assert record["kind"] == "independent" and record["validator_version"]
    assert FLAG not in json.dumps(record)
    # The terminal state cannot be overwritten afterwards.
    with pytest.raises(InvalidTransition):
        transition(state, RunStatus.SOLVING)
    assert is_terminal(state)


def test_rejected_candidate_returns_to_solving_with_feedback(challenge):
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": "flag{wrong}"}},
        {"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": FLAG}},
    ])
    assert result.state.status is RunStatus.SUCCEEDED
    assert result.state.verification_status is VerificationStatus.VERIFIED
    assert result.state.budget.flag_rejections == 1
    assert _turn_count(result) == 2, "the run went back to SOLVING and took another turn"
    recorded = [e.data["verdict"] for e in _events(result, "validation.recorded")]
    assert recorded == ["REJECTED", "VERIFIED"]
    # The feedback is a real message for the next turn and never contains the answer.
    feedback = result.state.context.failure_memory
    assert any("拒绝" in item for item in feedback)
    assert all(FLAG not in item for item in feedback)
    report = (result.run_dir / "report.md").read_text(encoding="utf-8")
    assert "验收状态: **VERIFIED**" in report and "候选拒绝次数: 1" in report


def test_rejection_limit_exhausts_the_run(challenge):
    wrong = {"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": "flag{nope}"}}
    result = _solve(challenge, [wrong] * 5)
    assert result.state.status is RunStatus.EXHAUSTED
    assert result.state.stop_code is StopCode.FLAG_REJECTION_LIMIT
    assert result.state.verification_status is VerificationStatus.REJECTED
    assert result.state.budget.flag_rejections == 3
    # The same candidate is one question: it is judged once and the decision is
    # reused, so there is one validation and not one per submission.
    assert len(_events(result, "validation.recorded")) == 1
    assert _events(result, "validation.recorded")[0].data["validation_id"] == "FV-001"


def test_the_same_candidate_is_judged_only_once(challenge):
    """A repeated submission reuses the decision; the judge is not asked again."""
    result, judge = _solve_with_judge(challenge, [
        {"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": "flag{wrong}"}},
        {"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": "flag{wrong}"}},
    ])
    assert judge.asked == ["flag{wrong}"], "the judge was asked about the same candidate twice"
    # The decision is written once: one validation, not one per submission.
    recorded = _events(result, "validation.recorded")
    assert len(recorded) == 1
    assert recorded[0].data["verdict"] == "REJECTED"
    # The repeated submission still walks the rejection: the run stays bounded.
    assert result.state.budget.flag_rejections == 2
    assert result.state.verification_status is VerificationStatus.REJECTED
    # The candidate keeps the decision it was given.
    candidate = result.state.candidates[0]
    assert candidate.candidate_value == "flag{wrong}"
    assert candidate.independent_verdict == "rejected"


def test_a_candidate_that_comes_back_is_judged_once(challenge):
    """A, B, A: every distinct candidate is judged once and A keeps its decision."""
    result, judge = _solve_with_judge(challenge, [
        {"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": "flag{first}"}},
        {"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": "flag{second}"}},
        {"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": "flag{first}"}},
    ])
    # One question per candidate: the judge hears about A once and about B once.
    assert judge.asked == ["flag{first}", "flag{second}"]
    recorded = _events(result, "validation.recorded")
    assert len(recorded) == 2, "a repeated candidate wrote a second validation"
    assert [e.data["validation_id"] for e in recorded] == ["FV-001", "FV-002"]
    # The last judgement of the run is the one that was already made for A.
    assert result.flag_validation is not None
    assert result.flag_validation.validation_id == "FV-001"
    import hashlib
    first = "sha256:" + hashlib.sha256(b"flag{first}").hexdigest()
    assert result.flag_validation.candidate_hash == first
    # Both candidates keep their own decision.
    verdicts = {c.candidate_value: c.independent_verdict for c in result.state.candidates}
    assert verdicts == {"flag{first}": "rejected", "flag{second}": "rejected"}


def test_a_repeated_submission_keeps_the_run_terminal_entry(challenge):
    """The run that was solved stays solved: the repeat never reopens it."""
    result, judge = _solve_with_judge(challenge, [
        {"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": FLAG}},
    ])
    assert result.state.status is RunStatus.SUCCEEDED
    assert len(_events(result, "run.succeeded")) == 1
    assert len(_events(result, "run.finished")) == 1
    assert len(_events(result, "validation.recorded")) == 1
    assert judge.asked == [FLAG]


def test_a_value_the_target_never_said_is_not_a_success(tmp_path):
    """T08: no independent validator -> the target's own bytes judge the value."""
    root = tmp_path / "chall"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "a.txt").write_text("x", encoding="utf-8")
    (root / "description.md").write_text("d", encoding="utf-8")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: fmt\ntitle: Fmt\n"
        "description: description.md\nattachments: [attachments/a.txt]\n"
        "runtime: {kind: static, profile: base, network_profile: offline}\n"
        f"flag: {{format_regex: '{FORMAT_REGEX}', validator_ref: 'format:fmt'}}\n",
        encoding="utf-8",
    )
    loaded = LocalChallengeAdapter(validators_root=_registry(tmp_path, "format:fmt")).load(root)
    client = MockLLMClient()
    client.set_actions([
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{anything_here}"}},
        {"kind": "tool_call", "tool_name": "workspace.read",
         "arguments": {"path": "attachments/a.txt"}},
        {"kind": "finish", "status": "abort"},
    ])
    result = Orchestrator(settings=Settings.load()).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=5)
    # A candidate the target never said does not end the run: the next action still executes.
    assert _events(result, "tool.started"), "the run must continue after a refused candidate"
    assert result.state.status is RunStatus.STOPPED
    assert result.state.verification_status is VerificationStatus.REJECTED
    assert result.state.final_answer is None
    assert result.flag_validation.validation_kind == "target_output"
    assert not _events(result, "run.succeeded")


def test_format_rejection_feedback_describes_the_shape(tmp_path):
    root = tmp_path / "chall"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "a.txt").write_text("x", encoding="utf-8")
    (root / "description.md").write_text("d", encoding="utf-8")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: fmt\ntitle: Fmt\n"
        "description: description.md\nattachments: [attachments/a.txt]\n"
        "runtime: {kind: static, profile: base, network_profile: offline}\n"
        f"flag: {{format_regex: '{FORMAT_REGEX}', validator_ref: 'format:fmt'}}\n",
        encoding="utf-8",
    )
    loaded = LocalChallengeAdapter(validators_root=_registry(tmp_path, "format:fmt")).load(root)
    client = MockLLMClient()
    client.set_actions([
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{missing_brace"}},
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{anything_here}"}},
    ])
    result = Orchestrator(settings=Settings.load()).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=5)
    assert result.state.status is RunStatus.STOPPED
    # A shape error is counted apart from the refusals of the value itself.
    assert result.state.budget.format_rejections == 1
    assert result.state.budget.flag_rejections == 1
    assert any("结尾应为" in item and "'}'" in item
               for item in result.state.context.failure_memory)


def test_format_validator_requires_full_match():
    from ctf_harness.verify.format_validator import FormatFlagValidator
    validator = FormatFlagValidator()
    good = validator.validate("flag{abc}", "format:x", "R-1", format_regex=FORMAT_REGEX)
    assert good.status == "format_valid" and good.validation_kind == "format"
    # A substring hit is not a valid deliverable.
    assert validator.validate("junk flag{abc} trailing", "format:x", "R-1",
                              format_regex=FORMAT_REGEX).status == "rejected"


def test_an_unknown_validator_ref_is_judged_by_the_target(tmp_path):
    root = tmp_path / "chall"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "a.txt").write_text("x", encoding="utf-8")
    (root / "description.md").write_text("d", encoding="utf-8")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: none\ntitle: None\n"
        "description: description.md\nattachments: [attachments/a.txt]\n"
        "runtime: {kind: static, profile: base, network_profile: offline}\n"
        f"flag: {{format_regex: '{FORMAT_REGEX}', validator_ref: 'ctfd:1'}}\n",
        encoding="utf-8",
    )
    loaded = LocalChallengeAdapter(validators_root=_registry(tmp_path, "ctfd:1")).load(root)
    client = MockLLMClient()
    client.set_actions([{"kind": "tool_call", "tool_name": "candidate.submit",
                         "arguments": {"candidate": "flag{abc}"}}])
    result = Orchestrator(settings=Settings.load()).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=5)
    assert result.state.status is RunStatus.STOPPED
    assert result.state.verification_status is VerificationStatus.REJECTED


def test_regex_match_alone_never_succeeds(challenge):
    """A flag-shaped string in tool output is located, not accepted."""
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "workspace.write",
         "arguments": {"path": "out.txt", "content": f"result\n{FLAG}\n"}},
        {"kind": "tool_call", "tool_name": "workspace.read", "arguments": {"path": "out.txt"}},
        {"kind": "finish", "status": "abort", "summary": "giving up"},
    ])
    located = _events(result, "flag.candidate_found")
    assert len(located) == 1 and located[0].data["first_seen_attempt_id"] == "A-002"
    assert result.state.status is RunStatus.STOPPED
    assert result.state.verification_status is VerificationStatus.NOT_CHECKED
    assert result.state.final_answer is None


def test_legacy_finish_submits_located_candidate(challenge):
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "workspace.write",
         "arguments": {"path": "out.txt", "content": f"result\n{FLAG}\n"}},
        {"kind": "tool_call", "tool_name": "workspace.read", "arguments": {"path": "out.txt"}},
        {"kind": "finish", "status": "candidate_found", "candidate_flag": None},
    ])
    assert result.state.status is RunStatus.SUCCEEDED
    assert result.state.final_answer == FLAG


def test_invalid_arguments_are_a_real_error_not_an_execution(challenge):
    """T06: the model gets the schema error back; nothing is executed."""
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "sandbox.exec", "arguments": {"argv": []}},
        {"kind": "finish", "status": "abort"},
    ])
    failed = _events(result, "tool.failed")
    assert len(failed) == 1 and failed[0].data["status"] == "invalid_arguments"
    assert "args.argv" in failed[0].data["summary"]
    assert not _events(result, "tool.started")
    assert result.state.budget.tool_calls_used == 0
    assert any("工具参数校验失败" in item for item in result.state.context.failure_memory)
    assert result.state.status is RunStatus.STOPPED and result.state.stop_code is StopCode.MODEL_STOPPED


def test_unparsable_output_stops_after_bounded_repairs(challenge):
    from ctf_harness.llm.base import LLMResponse
    loaded, validators = challenge
    client = MockLLMClient()
    client.set_actions([])
    client.generate = lambda messages, tools, cfg: LLMResponse(text="not json at all", tool_calls=[])
    result = Orchestrator(settings=Settings.load(),
                          local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=10)
    assert result.state.status is RunStatus.STOPPED
    assert result.state.stop_code is StopCode.INVALID_ACTION_LIMIT
    assert result.state.budget.model_requests == 3
    assert result.state.budget.repair_requests == 2
    assert len(_events(result, "action.invalid")) == 3
    assert not _events(result, "tool.started"), "a parse failure never fabricates a tool result"


def test_truncated_output_is_recorded(challenge):
    """T07: finish_reason=length and the real output limit are kept."""
    from ctf_harness.llm.base import LLMResponse
    loaded, validators = challenge
    client = MockLLMClient()
    responses = iter([
        LLMResponse(text='{"kind":"finish","status":"abort"}', tool_calls=[], finish_reason="length"),
        LLMResponse(text=json.dumps({"kind": "finish", "status": "abort"}), tool_calls=[],
                    finish_reason="stop"),
    ])
    client.generate = lambda messages, tools, cfg: next(responses)
    result = Orchestrator(settings=Settings.load(),
                          local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=5)
    responded = _events(result, "model.responded")
    assert responded[0].data["finish_reason"] == "length"
    # The recorded limit is the one the model was actually given, not a constant.
    limit = Settings.load().output_limit()
    assert _events(result, "model.requested")[0].data["max_output_tokens"] == limit
    invalid = _events(result, "action.invalid")
    assert invalid[0].data == {"reason": "output_truncated", "max_output_tokens": limit}
    assert any("截断" in item for item in result.state.context.failure_memory)


def test_repeated_action_with_new_feedback_is_not_a_stall(challenge):
    """T14: the same read twice, different content -> no stall and no repeat hint."""
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "workspace.write",
         "arguments": {"path": "n.txt", "content": "value 1"}},
        {"kind": "tool_call", "tool_name": "workspace.read", "arguments": {"path": "n.txt"}},
        {"kind": "tool_call", "tool_name": "workspace.write",
         "arguments": {"path": "n.txt", "content": "value 2"}},
        {"kind": "tool_call", "tool_name": "workspace.read", "arguments": {"path": "n.txt"}},
        {"kind": "finish", "status": "abort"},
    ])
    reads = [a for a in result.attempts if a.action["tool"] == "workspace.read"]
    assert len(reads) == 2 and all(a.outcome.value == "accepted" for a in reads)
    assert result.state.budget.consecutive_no_progress == 0
    assert not any("完全相同的反馈" in item for item in result.state.context.failure_memory)



def test_returning_to_a_format_rejection_clears_the_previous_candidate_result(challenge):
    values = ("bad-shape", "flag{fixture_wrong}", "bad-shape")
    actions = [
        {"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": value}}
        for value in values
    ]
    result = _solve(challenge, actions, max_steps=3)
    assert result.state.candidate_flag == values[-1]
    assert result.state.verification_status is VerificationStatus.REJECTED
    assert result.flag_validation is None
    assert len(_events(result, "validation.recorded")) == 2
