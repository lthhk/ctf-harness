"""Build evaluated records from the repository (design doc §10).

The record is derived from stored rows only: a run is evaluated from what was
persisted, never from a live object that might differ from the database.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from ..storage.repository import RunStore
from .metrics import REJECTED, VERIFIED, RunRecord, attribute_failure


def runtime_seconds(snap: dict[str, Any]) -> float | None:
    """Wall time between the run's creation and its end, when both are known."""
    started, ended = snap.get("created_at"), snap.get("ended_at")
    if not started or not ended:
        return None
    try:
        start = datetime.fromisoformat(str(started))
        end = datetime.fromisoformat(str(ended))
    except ValueError:
        return None
    return round((end - start).total_seconds(), 3)


def _event_data(event: dict[str, Any]) -> dict[str, Any]:
    """The payload of an event row; the store calls it payload, the log calls it data."""
    return event.get("data") or event.get("payload") or {}


def validation_events(store: RunStore, run_id: str, page: int = 500) -> list[dict[str, Any]]:
    """Every validation event of the run, read by seq.

    The general event read is a slice of the first events of the run, so a
    verdict that was recorded late would never be seen. The validation events
    are read on their own, page by page, so every verdict of the run is there.
    """
    out: list[dict[str, Any]] = []
    after_seq = 0
    while True:
        rows = store.events(run_id, after_seq, page, types=["validation.recorded"])
        if not rows:
            break
        out.extend(rows)
        last_seq = int(rows[-1].get("seq") or 0)
        if last_seq <= after_seq:
            break  # the read does not move forward: stop instead of looping
        after_seq = last_seq
    return out


def independent_verdict_from_events(events: list[dict[str, Any]], run_id: str = "") -> str:
    """The run's own independent verdict, read from the recorded validations.

    A verdict counts only when the event is an independent validation of this
    run that names the candidate, the validator and the validator version, and
    states VERIFIED or REJECTED. Four things never count: a shape rejection
    (the old runs wrote it as an independent validation), a format binding (it
    only checks the shape), a judgement made after the fact (kind=revalidation)
    and an event that states no verdict at all.

    Returns VERIFIED, REJECTED, or "" when the run has no independent verdict.
    """
    verdict = ""
    for event in events:
        if event.get("event_type") != "validation.recorded":
            continue
        event_run = str(event.get("run_id") or "")
        if run_id and event_run and event_run != run_id:
            continue  # a validation of another run never judges this one
        data = _event_data(event)
        if str(data.get("kind") or "") != "independent":
            continue  # a format check or a later re-judgement is not the verdict
        if str(data.get("validator_ref") or "").startswith("format:"):
            continue  # a shape binding never judges the answer
        if data.get("format_rejections") is not None:
            # A legacy row: the format rejection was written as an independent
            # validation. It never judged the candidate.
            continue
        if not (data.get("candidate_hash") and data.get("validator_ref")
                and data.get("validator_version")):
            continue  # without the candidate, the judge and its version there is no fact
        stated = str(data.get("verdict") or "")
        if stated == VERIFIED:
            return VERIFIED
        if stated == REJECTED:
            verdict = REJECTED
    return verdict


def all_events(store: RunStore, run_id: str, page: int = 500) -> list[dict[str, Any]]:
    """Every event of a run, read page by page.

    A single `store.events(run_id, 0, 10_000)` returns at most 10 000 rows, and
    every counter derived from that list silently under-counts beyond it. A long
    run emits several events per turn, so the limit is reachable, not theoretical.
    """
    out: list[dict[str, Any]] = []
    after_seq = 0
    while True:
        rows = store.events(run_id, after_seq, page)
        if not rows:
            break
        out.extend(rows)
        last_seq = int(rows[-1].get("seq") or 0)
        if last_seq <= after_seq:
            break  # the read does not move forward: stop instead of looping
        after_seq = last_seq
    return out


def record_from_store(store: RunStore, run_id: str) -> RunRecord:
    """One evaluated run, assembled from the repository."""
    snap = store.snapshot(run_id)
    usage = store.usage_summary(run_id)
    calls = store.model_calls(run_id)
    tools = store.tool_calls(run_id)
    events = all_events(store, run_id)
    # The verdicts are read on their own: a slice of the first events of the run
    # would miss a verdict that was recorded late.
    validations = validation_events(store, run_id)
    manifest = store.get_manifest(run_id) or {}
    effective = manifest.get("effective_config", {}) or {}

    # Compliance comes from explicit events, never from the absence of an error:
    # action.validated says the output parsed and validated, action.invalid says
    # it did not. A turn without any model output is an infrastructure failure and
    # stays out of the compliance denominator.
    turns: dict[str, dict[str, Any]] = {}
    for event in events:
        data = _event_data(event)
        turn_id = str(data.get("turn_id") or "")
        kind = event["event_type"]
        if not turn_id:
            continue
        entry = turns.setdefault(turn_id, {"outputs": 0, "validated": False,
                                           "repair_index": None, "invalid": False})
        if kind == "model.responded":
            entry["outputs"] += 1
        elif kind == "action.validated":
            entry["validated"] = True
            entry["repair_index"] = int(data.get("repair_index") or 0)
        elif kind == "action.invalid":
            entry["invalid"] = True
    with_output = [entry for entry in turns.values() if entry["outputs"]]
    responses = len(with_output)
    first_valid = sum(1 for entry in with_output
                      if entry["validated"] and entry["repair_index"] == 0)
    repaired = sum(1 for entry in with_output
                   if entry["validated"] and (entry["repair_index"] or 0) > 0)
    invalid = sum(1 for entry in with_output if not entry["validated"])
    repair_attempted = sum(1 for entry in with_output if entry["invalid"])
    repair_succeeded = sum(1 for entry in with_output
                           if entry["invalid"] and entry["validated"])

    # Every dispatched attempt counts: a request that failed is still a request.
    api_dispatched = sum(1 for e in events if e["event_type"] == "model.requested") + sum(
        1 for e in events if e["event_type"] == "model.error")
    api_answered = sum(1 for e in events if e["event_type"] == "model.responded")
    rate_limited = sum(1 for e in events if e["event_type"] == "model.error"
                       and _event_data(e).get("error_code") == "rate_limited")

    # Repetition is judged by the progress assessments, not by text matching.
    assessments = [e for e in events if e["event_type"] == "progress.assessed"]
    unchanged = sum(1 for e in assessments
                    if _event_data(e).get("state") == "unchanged")
    truncated = sum(1 for e in events if e["event_type"] == "action.invalid"
                    and _event_data(e).get("reason") == "output_truncated")
    compactions = sum(1 for e in events if e["event_type"] == "context.compacted")
    feedback = sum(1 for e in events
                   if e["event_type"] in ("action.invalid", "tool.failed"))
    repeated = sum(1 for e in events if e["event_type"] == "tool.failed"
                   and "完全相同" in str(_event_data(e).get("summary", "")))
    incomplete = sum(1 for t in tools if t["status"] in ("RUNNING", "UNKNOWN"))
    tool_ok = sum(1 for t in tools if t["status"] == "ok")
    skill_catalog_calls = sum(1 for t in tools if t.get("tool") == "skill.list")
    skill_read_calls = sum(1 for t in tools if t.get("tool") == "skill.read")
    # A skill whose body the control side injected was applied without a tool call.
    skills_injected = 0
    for e in events:
        if e["event_type"] == "skill.loaded" and _event_data(e).get("mode") == "body_injected":
            skills_injected += len(_event_data(e).get("skills") or [])
    known_usage = usage["reported"] + usage["estimated"]

    record = RunRecord(
        run_id=run_id,
        challenge_id=snap.get("challenge_id", ""),
        task_id=snap.get("task_id") or "",
        model_id=snap.get("model_id", ""),
        model_revision=manifest.get("model_revision", ""),
        config_digest=str(effective.get("digest", "")),
        task_digest=manifest.get("challenge_snapshot_sha256", ""),
        status=snap.get("status", ""),
        verification_status=snap.get("verification_status", "NOT_CHECKED"),
        independent_verdict=independent_verdict_from_events(validations, run_id),
        stop_code=snap.get("stop_code"),
        execution_origin=snap.get("execution_origin", ""),
        interaction=snap.get("interaction", "autonomous"),
        source=snap.get("source", "native"),
        ingest_method=snap.get("ingest_method", "native"),
        evaluation_scope=snap.get("evaluation_scope", "full"),
        input_tokens=usage["input_tokens"] if known_usage else None,
        output_tokens=usage["output_tokens"] if known_usage else None,
        usage_reported=usage["reported"],
        usage_estimated=usage["estimated"],
        usage_unknown=usage["unknown"],
        model_requests=usage["requests"],
        repair_requests=usage["repairs"],
        tool_calls=len(tools),
        tool_ok=tool_ok,
        tool_incomplete=incomplete,
        responses_needing_action=responses,
        first_valid_actions=first_valid,
        repaired_valid_actions=repaired,
        invalid_responses=invalid,
        repair_attempted=repair_attempted,
        repair_succeeded=repair_succeeded,
        api_requests_dispatched=api_dispatched,
        api_requests_answered=api_answered,
        rate_limited_requests=rate_limited,
        progress_assessments=len(assessments),
        unchanged_assessments=unchanged,
        skill_catalog_calls=skill_catalog_calls,
        skill_read_calls=skill_read_calls,
        skills_injected=skills_injected,
        repeated_feedback=repeated,
        feedback_total=feedback,
        truncated_outputs=truncated,
        context_compactions=compactions,
        # A run that died inside our own code is not an infrastructure failure.
        infra_error=((snap.get("status") == "FAILED"
                      and snap.get("stop_code") != "harness_error")
                     or snap.get("stop_code") == "empty_response"),
        interrupted=snap.get("status") == "INTERRUPTED",
        chain_valid=store.chain_valid(run_id),
    )
    record.failure_category = attribute_failure(record)
    record.runtime_s = runtime_seconds(snap)
    return record
