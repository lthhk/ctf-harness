"""P0 unit tests: schemas, budget, state, artifact hashing (design doc §12.1)."""
import pytest
from pydantic import ValidationError

from ctf_harness.models.challenge import ChallengeSpec, RuntimeSpec, FlagSpec
from ctf_harness.models.run import RunState, RunStatus, BudgetState
from ctf_harness.core.state import transition, InvalidTransition, can_transition
from ctf_harness.core.budget import Budget
from ctf_harness.tools.artifact import ArtifactStore


@pytest.mark.p0
def test_challenge_schema_rejects_extra_fields():
    with pytest.raises(ValidationError):
        ChallengeSpec(challenge_id="x", title="x", runtime=RuntimeSpec(profile="base"),
                      flag=FlagSpec(validator_ref="local:x"), evil_field="nope")


@pytest.mark.p0
def test_challenge_schema_valid():
    spec = ChallengeSpec(challenge_id="x", title="X", runtime=RuntimeSpec(profile="crypto-basic"),
                         flag=FlagSpec(validator_ref="local:x"))
    assert spec.submission.enabled is False
    assert spec.flag.format_regex.startswith("^flag")


@pytest.mark.p0
def test_state_machine_legal_and_illegal():
    s = RunState(run_id="R-1")
    transition(s, RunStatus.PREPARING)
    transition(s, RunStatus.RECON)
    transition(s, RunStatus.SOLVING)
    assert not can_transition(RunStatus.CREATED, RunStatus.SUCCEEDED)
    with pytest.raises(InvalidTransition):
        transition(s, RunStatus.CREATED)


@pytest.mark.p0
def test_budget_exhaustion():
    s = RunState(run_id="R-1", budget=BudgetState(tool_calls_used=60, tool_calls_limit=60))
    b = Budget(s)
    assert not b.ok()
    assert "tool_call" in b.exhausted_reason()


@pytest.mark.p0
def test_artifact_hash_dedup(tmp_path):
    store = ArtifactStore(tmp_path, "R-1")
    uri1, a1 = store.put(b"hello", "tool_output")
    uri2, a2 = store.put(b"hello", "tool_output")
    assert uri1 == uri2 == "artifact://sha256/" + a1.sha256
    assert a1.sha256 == a2.sha256
    assert store.get(uri1) == b"hello"


@pytest.mark.p0
def test_artifact_read_range(tmp_path):
    store = ArtifactStore(tmp_path, "R-1")
    uri, _ = store.put(b"line1\nline2\nline3", "tool_output")
    assert store.read_range(uri, line_range=(1, 2)) == "line2"
    assert store.read_range(uri, keyword="line3") == "line3"
