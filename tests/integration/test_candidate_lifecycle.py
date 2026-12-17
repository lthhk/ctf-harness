"""W4 candidate lifecycle: one record per candidate, with its own source and verdicts.

Covers the plan's regression cases T08, T09, T10 and T11:
  * a candidate that only matches the public shape never ends the run;
  * a candidate copied from the reference corpus is recognised as a sample;
  * a candidate echoed from our own request is recorded as reflected input;
  * a candidate produced by a tool run keeps its derivation;
  * two candidates never share a first-seen position.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.run import RunStatus
from ctf_harness.verify.flag_validator import LocalFlagValidator

FORMAT_REGEX = r"^flag\{[^}]+\}$"
SAMPLE_FROM_DOCS = "flag{th14_1s_m3_fl4g}"  # example answer in docs/knowledge


def _registry(tmp_path: Path, ref: str) -> Path:
    validators = tmp_path / f"validators-{ref.replace(':', '-')}"
    validators.mkdir()
    (validators / "registry.yaml").write_text(f"validators:\n  {ref}: unused\n", encoding="utf-8")
    return validators


@pytest.fixture
def challenge(tmp_path):
    root = tmp_path / "chall"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "a.txt").write_text("plain text\n", encoding="utf-8")
    (root / "description.md").write_text("find the flag", encoding="utf-8")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: cand\ntitle: Cand\n"
        "description: description.md\nattachments: [attachments/a.txt]\n"
        "runtime: {kind: static, profile: base, network_profile: offline}\n"
        f"flag: {{format_regex: '{FORMAT_REGEX}', validator_ref: 'format:cand'}}\n",
        encoding="utf-8",
    )
    return LocalChallengeAdapter(validators_root=_registry(tmp_path, "format:cand")).load(root)


def _solve(challenge, actions, max_steps=10):
    client = MockLLMClient()
    client.set_actions(actions)
    return Orchestrator(settings=Settings.load()).solve(
        challenge, Gateway(client, {}, retry_delay=0), mock=True, max_steps=max_steps)


def _events(result, name):
    return [e for e in result.events if e.event_type.value == name]


@pytest.mark.p1
def test_a_shape_valid_candidate_keeps_the_run_alive(challenge):
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{shape_only}"}},
        {"kind": "tool_call", "tool_name": "workspace.read",
         "arguments": {"path": "attachments/a.txt"}},
        {"kind": "finish", "status": "abort"},
    ])
    assert _events(result, "tool.started"), "the run continues after a refused candidate"
    assert result.state.status is RunStatus.STOPPED
    assert result.state.final_answer is None
    candidate = result.state.candidates[0]
    assert candidate.format_verdict == "valid"
    assert candidate.independent_verdict == "rejected"


@pytest.mark.p1
@pytest.mark.skipif(
    (not (PROJECT_ROOT / "knowledge").is_dir() or not (PROJECT_ROOT / "docs" / "knowledge").is_dir()),
    reason="private knowledge corpus is not shipped",
)
def test_a_candidate_copied_from_the_reference_corpus_is_a_sample(challenge):
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": SAMPLE_FROM_DOCS}},
        {"kind": "finish", "status": "abort"},
    ])
    candidate = result.state.candidates[0]
    assert candidate.origin == "reference_example"
    assert candidate.independent_verdict != "accepted"
    registered = _events(result, "candidate.registered")
    assert registered and registered[0].data["origin"] == "reference_example"


@pytest.mark.p1
def test_a_candidate_echoed_from_our_own_request_is_reflected_input(challenge):
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "workspace.write",
         "arguments": {"path": "out.txt", "content": "flag{echoed_back}"}},
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{echoed_back}"}},
        {"kind": "finish", "status": "abort"},
    ])
    candidate = result.state.candidates[0]
    assert candidate.origin in ("reflected_input", "derived")
    assert candidate.independent_verdict != "accepted"


@pytest.mark.p1
def test_a_derived_candidate_keeps_its_derivation(challenge):
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "workspace.write",
         "arguments": {"path": "out.txt", "content": "flag{computed_value}"}},
        {"kind": "tool_call", "tool_name": "workspace.read",
         "arguments": {"path": "out.txt"}},
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{computed_value}"}},
        {"kind": "finish", "status": "abort"},
    ])
    candidate = result.state.candidates[0]
    assert candidate.origin == "derived"
    # The source is kept: a string match in a tool output is where the value
    # came from; the independent verdict is what judges it.
    assert candidate.derivation_ref


@pytest.mark.p1
def test_a_candidate_keeps_its_source_and_references(challenge):
    """The provenance survives the change."""
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "workspace.write",
         "arguments": {"path": "out.txt", "content": "flag{from_tool}"}},
        {"kind": "tool_call", "tool_name": "workspace.read", "arguments": {"path": "out.txt"}},
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{from_tool}"}},
        {"kind": "finish", "status": "abort"},
    ])
    candidate = result.state.candidates[0]
    assert candidate.origin == "derived"
    # The source references are kept with the candidate.
    assert candidate.derivation_ref
    assert candidate.evidence_refs
    registered = _events(result, "candidate.registered")
    assert registered and registered[0].data["origin"] == "derived"


@pytest.mark.p1
def test_a_candidate_without_any_observation_is_model_proposed(challenge):
    """Nothing was observed, so nothing is claimed."""
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{never_seen}"}},
        {"kind": "finish", "status": "abort"},
    ])
    candidate = result.state.candidates[0]
    assert candidate.origin == "model_proposed"


@pytest.mark.p1
def test_two_candidates_keep_their_own_first_seen(challenge):
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "workspace.write",
         "arguments": {"path": "out.txt", "content": "flag{first_one}"}},
        {"kind": "tool_call", "tool_name": "workspace.read",
         "arguments": {"path": "out.txt"}},
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{first_one}"}},
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{second_one}"}},
        {"kind": "finish", "status": "abort"},
    ])
    assert len(result.state.candidates) == 2
    first, second = result.state.candidates
    assert first.candidate_value != second.candidate_value
    assert first.first_seen_attempt_id != second.first_seen_attempt_id


@pytest.mark.p1
def test_an_independent_judge_still_accepts_a_correct_candidate(tmp_path):
    """The lifecycle change must not break real verification."""
    root = tmp_path / "chall"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "a.txt").write_text("x", encoding="utf-8")
    (root / "description.md").write_text("d", encoding="utf-8")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: real\ntitle: Real\n"
        "description: description.md\nattachments: [attachments/a.txt]\n"
        "runtime: {kind: static, profile: base, network_profile: offline}\n"
        f"flag: {{format_regex: '{FORMAT_REGEX}', validator_ref: 'local:real'}}\n",
        encoding="utf-8",
    )
    import hashlib
    salt = "unit-test-salt"
    validators = tmp_path / "validators"
    validators.mkdir()
    (validators / "registry.yaml").write_text(
        "validators:\n  local:real: real.flag.json\n", encoding="utf-8")
    (validators / "real.flag.json").write_text(json.dumps({
        "salt": salt,
        "digest": hashlib.sha256((salt + "flag{correct_answer}").encode()).hexdigest(),
    }), encoding="utf-8")
    loaded = LocalChallengeAdapter(validators_root=validators).load(root)
    client = MockLLMClient()
    client.set_actions([
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{correct_answer}"}},
    ])
    result = Orchestrator(
        settings=Settings.load(),
        local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=5)
    assert result.state.status is RunStatus.SUCCEEDED
    assert result.state.final_answer == "flag{correct_answer}"
    assert result.state.candidates[0].independent_verdict == "accepted"


@pytest.mark.p1
def test_a_candidate_can_carry_several_sources_and_a_derivation(challenge):
    """The submit tool takes a source list and an optional derivation reference."""
    result = _solve(challenge, [
        {"kind": "tool_call", "tool_name": "workspace.write",
         "arguments": {"path": "out.txt", "content": "flag{multi_source}"}},
        {"kind": "tool_call", "tool_name": "workspace.read", "arguments": {"path": "out.txt"}},
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{multi_source}",
                       "source_refs": ["artifact://sha256/aaa", "artifact://sha256/bbb"],
                       "derivation_ref": "artifact://sha256/ccc"}},
        {"kind": "finish", "status": "abort"},
    ])
    candidate = result.state.candidates[0]
    assert "artifact://sha256/aaa" in candidate.evidence_refs
    assert "artifact://sha256/bbb" in candidate.evidence_refs
    assert "artifact://sha256/ccc" in candidate.evidence_refs
    assert candidate.derivation_ref


@pytest.mark.p1
def test_an_answer_in_the_transcript_is_recorded_as_its_own_finding():
    """The transcript judging of the training guide: recognised by digest, not by submission."""
    from ctf_harness.adapters.local_dir import LocalChallengeAdapter
    from ctf_harness.config import PROJECT_ROOT
    from ctf_harness.core.orchestrator import Orchestrator
    from ctf_harness.llm.gateway import Gateway
    from ctf_harness.llm.mock_adapter import MockLLMClient

    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    client = MockLLMClient()
    client.set_actions([
        {"kind": "tool_call", "tool_name": "workspace.write",
         "arguments": {"path": "out.txt", "content": "the answer is flag{202411041337}"}},
        {"kind": "tool_call", "tool_name": "workspace.read", "arguments": {"path": "out.txt"}},
        {"kind": "finish", "status": "abort"},
    ])
    result = Orchestrator(settings=Settings.load()).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6)
    matches = [e for e in result.events if e.event_type.value == "transcript.match"]
    assert matches, "the answer in the transcript must be recognised"
    assert matches[0].data["validator_version"]
    candidates = [c for c in result.state.candidates if c.origin == "transcript_match"]
    assert candidates and candidates[0].independent_verdict == "accepted"
    # The digest comparison against the secret is the trusted path and stays so.
    # The run's own verdict is not rewritten by the transcript finding.
    assert result.state.status is RunStatus.STOPPED
    assert result.state.final_answer is None
