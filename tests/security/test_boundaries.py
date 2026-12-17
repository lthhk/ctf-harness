"""P2 security tests (design doc §12.3). Local-subprocess is NOT a security boundary;
these verify the engineering constraints that ARE enforced."""
import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter, ChallengeValidationError
from ctf_harness.models.tool import ToolCall
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.models.challenge import ChallengeSpec, RuntimeSpec, FlagSpec
from ctf_harness.tools.workspace import Workspace


@pytest.mark.security
def test_challenge_rejects_path_traversal(tmp_path):
    (tmp_path / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: x\ntitle: X\n"
        "description: description.md\n"
        "attachments: [../outside.txt]\n"
        "runtime: {kind: static, profile: base, network_profile: offline}\n"
        "flag: {validator_ref: local:x}\n"
    )
    with pytest.raises(ChallengeValidationError):
        LocalChallengeAdapter().load(tmp_path)


@pytest.mark.security
def test_challenge_rejects_missing_validator(tmp_path):
    (tmp_path / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: nope\ntitle: X\n"
        "runtime: {kind: static, profile: base}\n"
        "flag: {validator_ref: local:does-not-exist}\n"
    )
    with pytest.raises(ChallengeValidationError):
        LocalChallengeAdapter().load(tmp_path)


@pytest.mark.security
def test_executor_env_strips_secrets(tmp_path, monkeypatch):
    from ctf_harness.sandbox.local_runtime import _build_env
    monkeypatch.setenv("LLM_API_KEY", "super-secret")
    monkeypatch.setenv("CTFD_TOKEN", "ctfd_secret")
    env = _build_env(["LLM_API_KEY", "CTFD_TOKEN"], tmp_path)
    assert "LLM_API_KEY" not in env and "CTFD_TOKEN" not in env
    assert not any("validators" in v for v in env.values())


@pytest.mark.security
def test_executor_cwd_confinement(tmp_path):
    from ctf_harness.sandbox.local_runtime import LocalSubprocessRuntime
    rt = LocalSubprocessRuntime(tmp_path, [])
    outcome = rt.run(["/bin/echo", "hi"], cwd="../outside", timeout_seconds=5)
    assert outcome.status.value == "policy_denied"


@pytest.mark.security
def test_network_tool_denied_in_offline(tmp_path):
    orch = Orchestrator()
    spec = ChallengeSpec(challenge_id="x", title="X", runtime=RuntimeSpec(profile="web-basic",
                         network_profile="offline"), flag=FlagSpec(validator_ref="local:x"))
    action = ToolCall(goal="fetch", tool_name="web.request",
                      arguments={"url": "http://target/"})
    decision = orch._policy_check(action, spec, "offline", [], Workspace(tmp_path))
    assert decision.denied is True
@pytest.mark.security
def test_fake_flag_not_accepted():
    from ctf_harness.verify.flag_validator import LocalFlagValidator
    v = LocalFlagValidator()
    result = v.validate("flag{fake_decoy}", "local:rsa-basic", "R-1")
    assert result.status == "rejected"
