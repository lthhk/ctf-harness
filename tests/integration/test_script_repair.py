"""P0 acceptance: model writes a script, it errors, model fixes and reruns successfully."""
import pytest

from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway


@pytest.mark.p0
def test_script_repair_loop(loaded_smoke):
    settings = Settings.load()
    script = PROJECT_ROOT / "tests" / "fixtures" / "mock_rsa_retry_sequence.jsonl"
    gateway = Gateway.build(settings.model_config(), mock=True, mock_script=script)
    result = Orchestrator(settings=settings).solve(loaded_smoke, gateway, mock=True, max_steps=10)

    execs = [a for a in result.attempts if a.action.get("tool") == "sandbox.exec"]
    assert len(execs) == 2, "one failing exec + one repaired exec"
    # First execution failed (syntax error), second succeeded
    assert execs[0].outcome.value in ("tool_misuse", "environment_issue")
    assert execs[1].outcome.value == "accepted"
    assert result.state.status.value == "SUCCEEDED"
    assert result.state.final_answer == "flag{202411041337}"
