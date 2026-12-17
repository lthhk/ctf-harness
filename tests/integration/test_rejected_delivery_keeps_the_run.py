"""A rejected delivery must not end the run.

The guide scores the highest level reached, so a wrong guess that ends the run
throws away everything the run still had to find.  The harness already tells
the model why a delivery was refused; the run has to go on so the model can
hand over the value that is actually right.
"""
from __future__ import annotations

import hashlib
import json

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.run import RunStatus, VerificationStatus
from ctf_harness.verify.flag_validator import LocalFlagValidator

FLAG = "flag{known_to_the_test}"
FORMAT_REGEX = r"^flag\{[^}]+\}$"


@pytest.fixture()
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
    (validators / "registry.yaml").write_text(
        "validators:\n  local:unit: unit.flag.json\n", encoding="utf-8")
    salt = "unit-test-salt"
    (validators / "unit.flag.json").write_text(
        json.dumps({"salt": salt,
                    "digest": hashlib.sha256((salt + FLAG).encode()).hexdigest()}),
        encoding="utf-8")
    loaded = LocalChallengeAdapter(validators_root=validators).load(root)
    return loaded, validators


def test_a_rejected_delivery_leaves_the_run_going(challenge):
    """The model hands over a wrong value first: the run may not end there."""
    loaded, validators = challenge
    client = MockLLMClient()
    client.set_actions([
        {"kind": "finish", "status": "candidate_found", "candidate_flag": "flag{not_the_one}"},
        {"kind": "finish", "status": "candidate_found", "candidate_flag": FLAG},
    ])
    orch = Orchestrator(settings=Settings.load(),
                        local_validator=LocalFlagValidator(validators_root=validators))
    result = orch.solve(loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6)
    # The wrong delivery was refused, the run went on, and the right one landed.
    assert result.state.verification_status is VerificationStatus.VERIFIED
    assert result.state.status is RunStatus.SUCCEEDED


def test_a_refused_delivery_tells_the_model_why(challenge):
    loaded, validators = challenge
    client = MockLLMClient()
    client.set_actions([
        {"kind": "finish", "status": "candidate_found", "candidate_flag": "flag{not_the_one}"},
        {"kind": "finish", "status": "abort", "summary": "done"},
    ])
    orch = Orchestrator(settings=Settings.load(),
                        local_validator=LocalFlagValidator(validators_root=validators))
    result = orch.solve(loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6)
    feedback = " ".join(str(getattr(m, "content", "") or "") for m in result.state.context.messages)
    assert "没有被验收器接受" in feedback
