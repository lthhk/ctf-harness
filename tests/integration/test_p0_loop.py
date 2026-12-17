"""P0 integration/e2e: full closed loop with Mock LLM (design doc §11 P0 acceptance)."""
import pytest

from ctf_harness.config import Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.retrieval.router import RetrievalRouter
from ctf_harness.skills.router import SkillRouter


@pytest.mark.p0
def test_p0_end_to_end(loaded_smoke, mock_script_path):
    settings = Settings.load()
    gateway = Gateway.build(settings.model_config(), mock=True, mock_script=mock_script_path)
    orch = Orchestrator(
        settings=settings,
        retrieval_router=RetrievalRouter(settings),
        skill_router=SkillRouter(settings.project_root / "skill_registry"),
    )
    result = orch.solve(loaded_smoke, gateway, mock=True)
    assert result.state.status.value == "SUCCEEDED"
    assert result.state.flag_status.value == "accepted"
    assert result.state.trace_status.value == "trace_supported"
    assert result.state.final_answer == "flag{202411041337}"
    assert (result.run_dir / "report.md").exists()
    assert (result.run_dir / "state.json").exists()
    assert (result.run_dir / "events.jsonl").exists()


@pytest.mark.p0
def test_p0_all_tool_calls_recorded(loaded_smoke, mock_script_path):
    settings = Settings.load()
    gateway = Gateway.build(settings.model_config(), mock=True, mock_script=mock_script_path)
    result = Orchestrator(settings=settings).solve(loaded_smoke, gateway, mock=True)
    started = [e for e in result.events if e.event_type.value == "tool.started"]
    completed = [e for e in result.events if e.event_type.value == "tool.completed"]
    assert len(started) >= 4
    assert len(started) == len(completed)  # every RUNNING reached COMPLETED
    # hash chain valid
    from ctf_harness.core.events import EventLog
    log = EventLog(result.run_dir / "events.jsonl", result.state.run_id)
    assert log.verify_chain()


@pytest.mark.p0
def test_p0_evidence_has_artifact_refs(loaded_smoke, mock_script_path):
    settings = Settings.load()
    gateway = Gateway.build(settings.model_config(), mock=True, mock_script=mock_script_path)
    result = Orchestrator(settings=settings).solve(loaded_smoke, gateway, mock=True)
    tool_ev = [e for e in result.evidence if e.kind.value == "tool_output"]
    assert tool_ev
    assert all(e.artifact_ref.startswith("artifact://sha256/") for e in tool_ev)
