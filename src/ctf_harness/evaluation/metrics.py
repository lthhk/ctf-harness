"""Evaluation metrics (design doc §10.2).

Only real-model, autonomous runs are counted: a Mock record or a human-assisted
run is never mixed into a real-model figure. Usage that the backend did not
report is counted as unknown and never folded into a token average.

Every metric that cannot be computed is reported as None (N/A) with the reason
next to it, rather than silently dropped or counted as a pass.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from typing import Any

VERIFIED = "VERIFIED"
FORMAT_VALID = "FORMAT_VALID"
REJECTED = "REJECTED"
UNAVAILABLE = "UNAVAILABLE"
ERROR = "ERROR"
NOT_CHECKED = "NOT_CHECKED"
# Bumped whenever a metric definition changes; old reports keep their version.
# metrics-v3: the independent verdict is an explicit fact of the run
# (RunRecord.independent_verdict), not the run status it may have derived from.
METRICS_SCHEMA_VERSION = "metrics-v3"


@dataclass
class RunRecord:
    """One evaluated run, derived from the repository (never from a live object)."""
    run_id: str
    challenge_id: str = ""
    task_id: str = ""
    model_id: str = ""
    model_revision: str = ""
    config_digest: str = ""
    task_digest: str = ""
    status: str = ""
    verification_status: str = NOT_CHECKED
    stop_code: str | None = None
    execution_origin: str = ""
    interaction: str = "autonomous"
    source: str = "native"
    # How the record entered the repository and what it may be judged on.
    ingest_method: str = "native"
    evaluation_scope: str = "full"
    # Usage: reported / estimated / unknown are kept apart.
    input_tokens: int | None = None
    output_tokens: int | None = None
    usage_reported: int = 0
    usage_estimated: int = 0
    usage_unknown: int = 0
    model_requests: int = 0
    model_turns: int = 0
    repair_requests: int = 0
    tool_calls: int = 0
    tool_ok: int = 0
    tool_incomplete: int = 0
    # Output compliance.
    responses_needing_action: int = 0
    first_valid_actions: int = 0
    repaired_valid_actions: int = 0
    # Responses that produced no valid action at all, even after the repair budget.
    invalid_responses: int = 0
    # Repairs actually attempted and the ones that produced a legal action.
    repair_attempted: int = 0
    repair_succeeded: int = 0
    # Dispatched requests and the ones that came back with a model output.
    api_requests_dispatched: int = 0
    api_requests_answered: int = 0
    rate_limited_requests: int = 0
    # Progress assessments and how many saw no change at all.
    progress_assessments: int = 0
    unchanged_assessments: int = 0
    # Listing a skill is not applying it: the two are counted apart.
    skill_catalog_calls: int = 0
    skill_read_calls: int = 0
    skills_injected: int = 0
    # Repetition and truncation.
    repeated_feedback: int = 0
    feedback_total: int = 0
    truncated_outputs: int = 0
    context_compactions: int = 0
    # Reliability.
    infra_error: bool = False
    interrupted: bool = False
    chain_valid: bool = True
    runtime_s: float | None = None
    failure_category: str = ""
    # The run's own independent verdict, read from the recorded validations.
    # "" means "no independent verdict": correctness is unknown, not a failure.
    # The run status above is not a verdict: a shape check sets it too.
    # It is the last field, so the older positional arguments keep their place.
    independent_verdict: str = ""


def eligible(record: RunRecord) -> bool:
    """Only real-model, autonomous, natively executed runs enter a real-model metric.

    An imported replay keeps its own ingest method: it never inherits the
    eligibility of a live execution.
    """
    return (record.execution_origin == "real_model"
            and record.interaction == "autonomous"
            and record.ingest_method == "native"
            and record.source == "native")


def has_independent_verdict(record: RunRecord) -> bool:
    """VERIFIED and REJECTED are independent verdicts; FORMAT_VALID is not.

    Only an explicitly recorded verdict counts. A run status that says REJECTED
    because the candidate did not match the shape is not a judgement.
    """
    return record.independent_verdict in (VERIFIED, REJECTED)


def pass_at_k(passed: list[bool], k: int) -> float | None:
    """1 - C(n-c, k)/C(n, k) for n attempts of which c passed. None when n < k."""
    n = len(passed)
    if n < k or k <= 0:
        return None
    c = sum(1 for p in passed if p)
    if n - c < k:
        return 1.0
    return 1.0 - math.comb(n - c, k) / math.comb(n, k)


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return numerator / denominator


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def compute_metrics(
    records: list[RunRecord],
    planned_runs: int | None = None,
    group_by: bool = True,
    scoring: Any = None,
) -> dict[str, Any]:
    """The §10.2 metric set for one experiment group.

    The scoring protocol is part of the result: it says what was judged.
    """
    from .scoring import ScoringProtocol
    protocol = scoring or ScoringProtocol()
    included = [r for r in records if eligible(r)]
    excluded = {
        "mock": sum(1 for r in records if r.execution_origin == "test"),
        "assisted": sum(1 for r in records if r.interaction == "assisted"),
        "legacy": sum(1 for r in records if r.source != "native"),
    }
    n = len(included)
    verdicts = [r for r in included if has_independent_verdict(r)]
    verified = [r for r in included if r.independent_verdict == VERIFIED]
    # A run without an independent verdict is unknown, never a failure.
    unverifiable = [r for r in included if not has_independent_verdict(r)]
    infra_errors = [r for r in included if r.infra_error]
    planned = planned_runs if planned_runs is not None else n

    # --- pass@1 / pass@k over the task set ---
    per_task: dict[str, list[bool]] = {}
    for r in included:
        per_task.setdefault(r.challenge_id or r.task_id, []).append(
            r.independent_verdict == VERIFIED)
    pass1 = _mean([pass_at_k(v, 1) for v in per_task.values() if pass_at_k(v, 1) is not None])
    k2_tasks = {t: v for t, v in per_task.items() if len(v) >= 2}
    pass2_values = [pass_at_k(v, 2) for v in k2_tasks.values()]
    pass2 = _mean([v for v in pass2_values if v is not None])

    # --- resource cost: unknown usage never enters an average ---
    known_usage = [r for r in included if r.input_tokens is not None]
    solved_usage = [r for r in known_usage if r.independent_verdict == VERIFIED]
    total_input = sum(r.input_tokens or 0 for r in known_usage)
    total_output = sum(r.output_tokens or 0 for r in known_usage)

    # --- output compliance ---
    responses = sum(r.responses_needing_action for r in included)
    first_valid = sum(r.first_valid_actions for r in included)
    repaired_valid = sum(r.repaired_valid_actions for r in included)

    # --- tools ---
    tool_total = sum(r.tool_calls for r in included)
    tool_ok = sum(r.tool_ok for r in included)

    # --- skill usage: a catalogue call is not an applied skill ---
    skill_catalog = sum(r.skill_catalog_calls for r in included)
    skill_reads = sum(r.skill_read_calls for r in included)
    skills_injected = sum(r.skills_injected for r in included)

    # --- repetition and truncation ---
    feedback_total = sum(r.feedback_total for r in included)
    repeated = sum(r.repeated_feedback for r in included)

    dispatched = sum(r.api_requests_dispatched for r in included)
    answered = sum(r.api_requests_answered for r in included)
    rate_limited = sum(r.rate_limited_requests for r in included)
    # A run that ends is either solved - the validator accepted the value it
    # delivered - or it is not.  There is no third state that counts as a
    # delivery without a verdict.
    delivered = sum(1 for r in included if r.status == "SUCCEEDED")
    repair_attempted = sum(r.repair_attempted for r in included)
    repair_succeeded = sum(r.repair_succeeded for r in included)
    assessments = sum(r.progress_assessments for r in included)
    unchanged = sum(r.unchanged_assessments for r in included)

    judged = [protocol.judge(record) for record in included]
    metrics: dict[str, Any] = {
        "metrics_schema_version": METRICS_SCHEMA_VERSION,
        "scoring": protocol.as_dict(),
        "scored": {
            "accepted": sum(1 for verdict in judged if verdict == "accepted"),
            "rejected": sum(1 for verdict in judged if verdict == "rejected"),
            "unknown": sum(1 for verdict in judged if verdict == "unknown"),
        },
        # What was left out and why: the exclusions are part of the result.
        "excluded": {
            "mock_or_test_origin": sum(1 for r in records if r.execution_origin != "real_model"),
            "assisted": sum(1 for r in records if r.interaction == "assisted"),
            "imported": sum(1 for r in records if r.ingest_method != "native"),
            "infrastructure_failures": len(infra_errors),
            "no_independent_verdict": len(unverifiable),
            "included": n,
        },
        # API 请求成功率：收到模型响应的已派发请求 / 全部已派发请求
        "api_request_success_rate": _rate(answered, dispatched),
        "api_requests_dispatched": dispatched,
        "api_requests_answered": answered,
        "rate_limited_ratio": _rate(rate_limited, dispatched),
        # 端到端交付率：产出了交付物且通过验收
        "end_to_end_delivery_rate": _rate(delivered, n),
        # 独立验收覆盖率
        "independent_verdict_coverage": _rate(len(verdicts), n),
        "unverifiable_runs": len(unverifiable),
        # 全量任务达成率
        "task_success_rate": _rate(len(verified), planned),
        "planned_runs": planned,
        "unverified_runs": len(included) - len(verified),
        "infra_error_runs": len(infra_errors),
        # 条件正确率
        "conditional_accuracy": _rate(len(verified), len(verdicts)),
        # pass@k
        "pass@1": pass1,
        "pass@2": pass2,
        "tasks": len(per_task),
        "tasks_without_2_repeats": sorted(set(per_task) - set(k2_tasks)),
        # 首次动作合规率 / 修复后合规率 / 修复成功率
        "structured_output_compliance": _rate(first_valid, responses),
        "structured_output_compliance_after_repair": _rate(
            responses - sum(r.invalid_responses for r in included), responses),
        "repair_attempted": repair_attempted,
        "repair_success_rate": _rate(repair_succeeded, repair_attempted),
        # 重复执行率：动作、观察与环境状态都不变的执行 / 实际执行
        "repeat_execution_rate": _rate(unchanged, assessments),
        # 工具正常完成率
        "tool_completion_rate": _rate(tool_ok, tool_total),
        "tool_calls": tool_total,
        # 资源成本
        "resource_cost": {
            "input_tokens": total_input or None,
            "output_tokens": total_output or None,
            "total_tokens": (total_input + total_output) or None,
            "model_requests": sum(r.model_requests for r in included),
            "model_turns": sum(r.model_turns for r in included),
            "repair_requests": sum(r.repair_requests for r in included),
            "tool_calls": tool_total,
            "runtime_s": _mean([r.runtime_s for r in included if r.runtime_s is not None]),
            "usage_reported_calls": sum(r.usage_reported for r in included),
            "usage_estimated_calls": sum(r.usage_estimated for r in included),
            "usage_unknown_calls": sum(r.usage_unknown for r in included),
            "tokens_per_solve": _mean([
                (r.input_tokens or 0) + (r.output_tokens or 0) for r in solved_usage]),
        },
        # 技能使用：列出目录不等于应用了技能
        "skill_usage": {
            "catalog_calls": skill_catalog,
            "read_calls": skill_reads,
            "skills_injected": skills_injected,
            "skills_applied_per_run": _mean([r.skill_read_calls + r.skills_injected for r in included]),
        },
        # 重复与截断（repeated_feedback 是旧信号；重复率以 progress.assessed 为准）
        "repetition_and_truncation": {
            "legacy_repeated_feedback_ratio": _rate(repeated, feedback_total),
            "legacy_repeated_feedback": repeated,
            "feedback_total": feedback_total,
            "truncated_outputs": sum(r.truncated_outputs for r in included),
            "context_compactions": sum(r.context_compactions for r in included),
        },
        # 工程可靠性
        "engineering_reliability": {
            "infra_errors": len(infra_errors),
            "interrupted_runs": sum(1 for r in included if r.interrupted),
            "incomplete_tool_calls": sum(r.tool_incomplete for r in included),
            "chain_valid_runs": sum(1 for r in included if r.chain_valid),
            "runs": n,
        },
        "failure_attribution": dict(Counter(
            r.failure_category for r in included if r.failure_category)),
        "excluded_runs": excluded,
        "runs": n,
    }
    if group_by:
        metrics["groups"] = group_metrics(included)
    return metrics


def group_metrics(records: list[RunRecord]) -> dict[str, Any]:
    """Runs are only comparable inside one model / config / task version group."""
    groups: dict[str, list[RunRecord]] = {}
    for r in records:
        key = f"{r.model_id}@{r.model_revision}|{r.config_digest}|{r.task_digest}"
        groups.setdefault(key, []).append(r)
    out: dict[str, Any] = {}
    for key, group in groups.items():
        verified = sum(1 for r in group if r.independent_verdict == VERIFIED)
        out[key] = {
            "runs": len(group),
            "verified": verified,
            "success_rate": _rate(verified, len(group)),
        }
    return out


def summarize_non_real(records: list[RunRecord]) -> dict[str, Any]:
    """A separate summary for runs that are not real-model experiments.

    Mock and human-assisted runs are never mixed into the real figures; they are
    reported here so the operator can see that they exist.
    """
    groups: dict[str, list[RunRecord]] = {}
    for r in records:
        if eligible(r):
            continue
        key = "mock" if r.execution_origin == "test" else (
            "assisted" if r.interaction == "assisted" else "legacy")
        groups.setdefault(key, []).append(r)
    out: dict[str, Any] = {}
    for key, group in groups.items():
        out[key] = {
            "runs": len(group),
            "succeeded": sum(1 for r in group if r.status == "SUCCEEDED"),
            "verified": sum(1 for r in group if r.independent_verdict == VERIFIED),
        }
    return out


def classify_failure(status: str, verification_status: str, stop_code: str | None,
                     truncated: int = 0, compactions: int = 0,
                     incomplete_tools: int = 0) -> str:
    """§10.4: a deterministic category, never a guess about the model's reasoning."""
    if stop_code == "provider_quota_exhausted":
        # The account cannot serve the request: neither the harness nor the
        # task is at fault, so it is checked before the FAILED status.
        return "provider_quota_exhausted"
    if stop_code == "harness_error":
        # The run died inside the harness's own code: neither the provider nor
        # the task is at fault, and it must not be counted as infrastructure.
        return "harness_error"
    if status == "FAILED":
        return "infrastructure_error"
    if verification_status == REJECTED:
        return "validation_rejected"
    if verification_status == ERROR:
        return "validation_error"
    if stop_code in ("max_steps_reached", "token_budget_exhausted", "wall_time_exhausted",
                     "tool_call_limit_exhausted"):
        return "budget_terminated"
    if stop_code == "model_stopped":
        return "model_stopped"
    if stop_code == "context_window_exceeded":
        # The projection did not fit the model's context window: a harness
        # limitation, neither a task failure nor a provider fault.
        return "context_window_exceeded"
    if stop_code == "output_truncated":
        # The reply was cut off at the output cap: a budget outcome of this
        # run, not a provider fault and not a task failure.
        return "output_truncated"
    if stop_code in ("flag_rejection_limit", "candidate_rejected"):
        # The validator refused the delivered value: the run ended without a
        # solution, which is the task's answer, not a fault of the harness.
        return "validation_rejected"
    if truncated:
        return "output_truncated"
    if compactions and incomplete_tools:
        return "context_or_tool_fault"
    return "unknown"


def attribute_failure(record: RunRecord) -> str:
    """The attribution of one evaluated record."""
    status = "FAILED" if record.infra_error else record.status
    return classify_failure(status, record.verification_status, record.stop_code,
                            record.truncated_outputs, record.context_compactions,
                            record.tool_incomplete)
