"""P3 integration: skill lifecycle, promotion gate, rollback (design doc §12.2)."""
import pytest

from ctf_harness.evolution.promotion import PromotionGate
from ctf_harness.evolution.experience_filter import ExperienceFilter
from ctf_harness.config import PROJECT_ROOT


@pytest.mark.p3
@pytest.mark.p3
def test_promotion_gate_never_auto_promotes():
    gate = PromotionGate()
    decision = gate.evaluate(PROJECT_ROOT / "skill_registry" / "crypto-rsa")
    assert decision["auto_promote_allowed"] is False
    assert "HUMAN APPROVAL" in decision["recommendation"]
    assert decision["checks"]["static"]["ok"]


@pytest.mark.p3
def test_promotion_requires_approval():
    gate = PromotionGate()
    out = gate.promote_to_active(PROJECT_ROOT / "skill_registry" / "crypto-rsa", approved=False)
    assert out["promoted"] is False


@pytest.mark.p3
@pytest.mark.p3
def test_experience_filter_positive():
    from ctf_harness.models.agent import FlagValidation, Attempt, AttemptOutcome
    fv = FlagValidation(validation_id="FV-1", run_id="R-1", candidate_hash="sha256:x",
                        status="accepted", validator_type="local")
    attempts = [Attempt(attempt_id="A-1", outcome=AttemptOutcome.accepted,
                        artifact_refs=["artifact://x"], observation_summary="solved")]
    filt = ExperienceFilter()
    assert filt.filter_positive(fv, attempts, "trace_supported") is True
    assert filt.filter_positive(fv, attempts, "shortcut_suspected") is False
