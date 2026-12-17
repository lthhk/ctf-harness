"""T25: evaluation metrics (design doc §10.2).

Only real-model, autonomous runs count. Usage the backend did not report is
counted as unknown and never folded into a token average. A metric that cannot
be computed is None (N/A), never a silent zero.
"""
from __future__ import annotations

import pytest

from ctf_harness.evaluation.metrics import (
    METRICS_SCHEMA_VERSION, RunRecord, attribute_failure, compute_metrics, pass_at_k,
    summarize_non_real,
)


def _record(**kwargs) -> RunRecord:
    """One run record.

    The independent verdict is an explicit fact of the run, so it is injected
    here: it is never inferred from the run status.
    """
    base = dict(
        run_id="R-1", challenge_id="c1", model_id="qwen3-14b", model_revision="rev1",
        status="SUCCEEDED", verification_status="VERIFIED", independent_verdict="VERIFIED",
        execution_origin="real_model",
        interaction="autonomous", source="native", input_tokens=1000, output_tokens=200,
        usage_reported=1, model_requests=1, tool_calls=2, tool_ok=2,
        responses_needing_action=1, first_valid_actions=1,
    )
    base.update(kwargs)
    return RunRecord(**base)


def test_pass_at_k_uses_the_binomial_formula():
    assert pass_at_k([True], 1) == 1.0
    assert pass_at_k([False], 1) == 0.0
    assert pass_at_k([True, False], 2) == 1.0
    assert pass_at_k([True, True], 2) == 1.0
    assert pass_at_k([False, False, False], 2) == 0.0
    assert pass_at_k([True, False, False], 2) == pytest.approx(2 / 3)
    # n < k is not computable and is reported as such.
    assert pass_at_k([True], 2) is None
    assert pass_at_k([], 1) is None


def test_only_real_autonomous_runs_are_counted():
    records = [
        _record(),
        _record(run_id="R-2", execution_origin="test"),          # mock
        _record(run_id="R-3", interaction="assisted"),           # human-assisted
        _record(run_id="R-4", source="legacy"),                  # imported history
    ]
    metrics = compute_metrics(records)
    assert metrics["runs"] == 1
    assert metrics["excluded_runs"] == {"mock": 1, "assisted": 1, "legacy": 1}
    non_real = summarize_non_real(records)
    assert non_real["mock"]["runs"] == 1 and non_real["assisted"]["runs"] == 1


def test_coverage_conditional_accuracy_and_success_rate():
    records = [
        _record(run_id="R-1", verification_status="VERIFIED", independent_verdict="VERIFIED"),
        _record(run_id="R-2", verification_status="REJECTED", independent_verdict="REJECTED"),
        _record(run_id="R-3", verification_status="FORMAT_VALID", independent_verdict=""),
        _record(run_id="R-4", verification_status="UNAVAILABLE", independent_verdict=""),
    ]
    metrics = compute_metrics(records, planned_runs=5)
    # Two of four runs have an independent verdict.
    assert metrics["independent_verdict_coverage"] == 0.5
    assert metrics["unverifiable_runs"] == 2
    # One of the five planned runs was independently verified.
    assert metrics["task_success_rate"] == 0.2
    assert metrics["planned_runs"] == 5
    assert metrics["unverified_runs"] == 3
    # One of the two verdicts was a pass.
    assert metrics["conditional_accuracy"] == 0.5


def test_conditional_accuracy_is_na_without_verdicts():
    metrics = compute_metrics([_record(verification_status="UNAVAILABLE",
                                       independent_verdict="")])
    assert metrics["conditional_accuracy"] is None
    assert metrics["independent_verdict_coverage"] == 0.0


def test_pass_at_1_and_pass_at_2():
    records = [
        _record(run_id="R-1", challenge_id="a"),
        _record(run_id="R-2", challenge_id="a"),
        _record(run_id="R-3", challenge_id="b"),
    ]
    metrics = compute_metrics(records)
    # pass@1 is the unbiased estimator c/n per task, averaged over the task set.
    assert metrics["pass@1"] == pytest.approx(1.0)
    # Task b has a single repetition, so pass@2 does not apply to it.
    assert metrics["pass@2"] == 1.0
    assert metrics["tasks_without_2_repeats"] == ["b"]


def test_unknown_usage_is_excluded_from_the_averages():
    records = [
        _record(run_id="R-1", input_tokens=1000, output_tokens=100),
        _record(run_id="R-2", input_tokens=None, output_tokens=None, usage_unknown=1),
    ]
    metrics = compute_metrics(records)
    cost = metrics["resource_cost"]
    assert cost["input_tokens"] == 1000 and cost["output_tokens"] == 100
    assert cost["usage_unknown_calls"] == 1
    # tokens_per_solve only averages the runs whose usage is known.
    assert cost["tokens_per_solve"] == 1100


def test_tokens_per_solve_is_na_without_a_verified_sample():
    records = [_record(verification_status="REJECTED", independent_verdict="REJECTED")]
    assert compute_metrics(records)["resource_cost"]["tokens_per_solve"] is None


def test_tool_completion_and_output_compliance():
    records = [_record(tool_calls=4, tool_ok=3, responses_needing_action=2,
                       first_valid_actions=1, repaired_valid_actions=1)]
    metrics = compute_metrics(records)
    assert metrics["tool_completion_rate"] == 0.75
    assert metrics["structured_output_compliance"] == 0.5
    # Both responses ended in a valid action, one of them only after a repair.
    assert metrics["structured_output_compliance_after_repair"] == 1.0


def test_repetition_truncation_and_reliability():
    records = [_record(feedback_total=4, repeated_feedback=1, truncated_outputs=2,
                       context_compactions=1, tool_incomplete=1, chain_valid=False)]
    metrics = compute_metrics(records)
    rep = metrics["repetition_and_truncation"]
    assert rep["legacy_repeated_feedback_ratio"] == 0.25
    assert rep["truncated_outputs"] == 2 and rep["context_compactions"] == 1
    rel = metrics["engineering_reliability"]
    assert rel["incomplete_tool_calls"] == 1 and rel["chain_valid_runs"] == 0


def test_failure_attribution_is_deterministic():
    assert attribute_failure(_record(infra_error=True)) == "infrastructure_error"
    assert attribute_failure(_record(verification_status="REJECTED")) == "validation_rejected"
    assert attribute_failure(_record(stop_code="max_steps_reached")) == "budget_terminated"
    assert attribute_failure(_record(stop_code="model_stopped")) == "model_stopped"
    assert attribute_failure(_record(truncated_outputs=1)) == "output_truncated"
    assert attribute_failure(_record()) == "unknown"


def test_runs_are_grouped_by_model_config_and_task():
    records = [
        _record(run_id="R-1", model_revision="rev1", config_digest="cfg-a", task_digest="t1"),
        _record(run_id="R-2", model_revision="rev2", config_digest="cfg-b", task_digest="t1"),
    ]
    groups = compute_metrics(records)["groups"]
    assert len(groups) == 2
    assert all(g["runs"] == 1 and g["success_rate"] == 1.0 for g in groups.values())


def test_no_runs_reports_na_instead_of_zero():
    metrics = compute_metrics([])
    assert metrics["runs"] == 0
    assert metrics["independent_verdict_coverage"] is None
    assert metrics["task_success_rate"] is None
    assert metrics["pass@1"] is None
    assert metrics["resource_cost"]["tokens_per_solve"] is None


def test_the_run_status_alone_is_not_an_independent_verdict():
    """A run that says REJECTED after a shape check has no verdict at all."""
    records = [
        _record(run_id="R-1", verification_status="REJECTED", independent_verdict=""),
        _record(run_id="R-2", verification_status="VERIFIED", independent_verdict="VERIFIED"),
    ]
    metrics = compute_metrics(records)
    # Only the second run was judged by an independent validator.
    assert metrics["independent_verdict_coverage"] == 0.5
    assert metrics["unverifiable_runs"] == 1
    assert metrics["conditional_accuracy"] == 1.0
    assert metrics["task_success_rate"] == 0.5
    # The run without a verdict is unknown, never a failure.
    assert metrics["scored"] == {"accepted": 1, "rejected": 0, "unknown": 1}


def test_an_explicit_rejection_is_a_verdict_and_a_missing_one_is_not():
    records = [
        _record(run_id="R-1", verification_status="REJECTED", independent_verdict="REJECTED"),
        _record(run_id="R-2", verification_status="REJECTED", independent_verdict=""),
    ]
    metrics = compute_metrics(records)
    assert metrics["independent_verdict_coverage"] == 0.5
    assert metrics["conditional_accuracy"] == 0.0
    assert metrics["scored"] == {"accepted": 0, "rejected": 1, "unknown": 1}


def test_the_metrics_definition_version_was_upgraded():
    """The verdict definition changed, so the version has to say so."""
    assert METRICS_SCHEMA_VERSION == "metrics-v3"
    assert compute_metrics([])["metrics_schema_version"] == "metrics-v3"


@pytest.mark.real_model
def test_real_model_metrics_need_a_real_backend():
    """The real-model path exists but needs credentials; without them the case is skipped."""
    from ctf_harness.config import Settings

    cfg = Settings.load().model_config()
    if not cfg.get("api_key_env") or not cfg.get("base_url"):
        pytest.skip("no real model backend configured")
    records = [_record()]
    metrics = compute_metrics(records)
    assert metrics["runs"] == 1
