"""W9 metrics and batch plan: strict definitions and durable slots.

Covers the plan's regression cases T29, T30 and T31:
  * the compliance denominators follow the turns that really produced an output;
  * a format rejection is not an independent verdict;
  * a planned batch keeps every slot, even when one attempt fails to start, and a
    replacement is traceable.
"""
from __future__ import annotations

import pytest

from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.evaluation.records import record_from_store
from ctf_harness.evaluation.metrics import (
    METRICS_SCHEMA_VERSION, RunRecord, compute_metrics, pass_at_k,
)
from ctf_harness.service import RunService
from ctf_harness.service.evaluation_service import EvaluationService, experiment_fingerprints


@pytest.fixture
def service(tmp_path):
    settings = Settings.load()
    settings.home = tmp_path
    svc = RunService(settings, recover=False)
    yield svc
    svc.close()


def _record(**kwargs) -> RunRecord:
    base = dict(run_id="R-1", challenge_id="c1", execution_origin="real_model",
                interaction="autonomous", source="native")
    base.update(kwargs)
    return RunRecord(**base)


@pytest.mark.p1
def test_a_turn_without_a_model_output_stays_out_of_the_compliance_denominator():
    """T29: an infrastructure failure is not an output compliance case."""
    record = _record(responses_needing_action=3, first_valid_actions=2,
                     invalid_responses=1, api_requests_dispatched=5, api_requests_answered=3)
    metrics = compute_metrics([record])
    assert metrics["structured_output_compliance"] == pytest.approx(2 / 3)
    assert metrics["api_request_success_rate"] == pytest.approx(3 / 5)


@pytest.mark.p1
def test_a_format_rejection_is_not_an_independent_verdict():
    """T30: FORMAT_VALID never counts as a judge decision."""
    record = _record(verification_status="FORMAT_VALID")
    metrics = compute_metrics([record])
    assert metrics["independent_verdict_coverage"] == 0
    assert metrics["conditional_accuracy"] is None
    assert metrics["unverifiable_runs"] == 1


@pytest.mark.p1
def test_the_metrics_carry_their_schema_version():
    metrics = compute_metrics([_record()])
    assert metrics["metrics_schema_version"] == METRICS_SCHEMA_VERSION


@pytest.mark.p1
def test_pass_at_k_keeps_its_formula():
    assert pass_at_k([True], 1) == 1.0
    assert pass_at_k([False, False], 1) == 0.0
    assert pass_at_k([True, False], 2) == 1.0
    assert pass_at_k([True], 2) is None


@pytest.mark.p1
def test_a_planned_batch_keeps_every_slot_when_one_start_fails(service, monkeypatch):
    """T31: ten planned attempts stay ten slots."""
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    evaluation = EvaluationService(service)
    original = service.create_run
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("backend refused the run")
        return original(*args, **kwargs)

    monkeypatch.setattr(service, "create_run", flaky)
    # The backend is configured; one attempt fails to start.
    original_config = service.settings.build_effective_config

    def configured(*args, **kwargs):
        return original_config(*args, **kwargs).with_overrides(credentials="configured")

    monkeypatch.setattr(service.settings, "build_effective_config", configured)
    evaluation.create_batch("stage-a", {"model": "mock"}, [task["task_id"]], repeats=10)
    batches = evaluation.batches()
    assert batches, "the batch must be recorded even when a slot failed"
    slots = evaluation.slots(batches[-1]["batch_id"])
    assert len(slots) == 10
    failed = [slot for slot in slots if slot["slot_status"] == "failed"]
    assert len(failed) == 1
    assert failed[0]["error_reason"]
    assert failed[0]["run_id"] is None


@pytest.mark.p1
def test_the_experiment_keeps_three_separate_fingerprints():
    """T29/T31: constraints decide comparability, treatment is the variable."""
    constraints = {"tasks": ["a", "b"], "budget": 60}
    treatment_a = {"skills": True}
    treatment_b = {"skills": False}
    fingerprints = experiment_fingerprints(constraints, treatment_a, {"run": 1})
    other = experiment_fingerprints(constraints, treatment_b, {"run": 1})
    assert fingerprints["constraints_digest"] == other["constraints_digest"]
    assert fingerprints["treatment_digest"] != other["treatment_digest"]
    assert fingerprints["run_digest"] == other["run_digest"], "the same run facts hash the same"
    changed_run = experiment_fingerprints(constraints, treatment_a, {"run": 2})
    assert changed_run["run_digest"] != fingerprints["run_digest"]


@pytest.mark.p1
def test_the_compliance_is_computed_from_the_stored_events(tmp_path):
    """The stored rows call the payload "payload"; the metric must still see it."""
    from ctf_harness.models.events import EventType
    from ctf_harness.service.run_service import RunService

    settings = Settings.load()
    settings.home = tmp_path
    service = RunService(settings, recover=False)
    try:
        store = service.store()
        store.register_task(challenge_id="c1", title="t", challenge_digest="d",
                            profile_ref="base", source_kind="local_dir",
                            source_ref="challs/rsa-basic", network_profile="offline")
        task = store.list_tasks()[0]
        store.begin_run("R-metrics", task["task_id"], {}, "c1", "qwen3-14b", "real_model")
        store.append_event("R-metrics", EventType.model_requested,
                           {"turn_id": "T-001", "attempt": 1})
        store.append_event("R-metrics", EventType.model_responded,
                           {"turn_id": "T-001", "purpose": "action"})
        store.append_event("R-metrics", EventType.action_validated,
                           {"turn_id": "T-001", "repair_index": 0, "parse_status": "ok"})
        record = evaluation_record = record_from_store(store, "R-metrics")
        assert record.responses_needing_action == 1
        assert record.first_valid_actions == 1
        metrics = compute_metrics([evaluation_record])
        assert metrics["structured_output_compliance"] == 1.0
        assert metrics["api_request_success_rate"] == 1.0
    finally:
        service.close()


@pytest.mark.p1
def test_the_scoring_protocol_is_part_of_the_result():
    """The result says what was judged and under which version."""
    from ctf_harness.evaluation.scoring import ScoringProtocol

    record = _record(verification_status="VERIFIED", independent_verdict="VERIFIED")
    unknown = _record(run_id="R-2", verification_status="FORMAT_VALID", independent_verdict="")
    rejected = _record(run_id="R-3", verification_status="REJECTED", independent_verdict="REJECTED")
    protocol = ScoringProtocol()
    metrics = compute_metrics([record, unknown, rejected])
    assert metrics["scoring"] == {"version": "scoring-v1", "scope": "candidate"}
    assert metrics["scored"] == {"accepted": 1, "rejected": 1, "unknown": 1}
    # A format-valid candidate is unknown, never a failure.
    assert protocol.judge(unknown) == "unknown"
    assert protocol.judge(record) == "accepted"
    # The run status alone never accepts an answer.
    assert protocol.judge(_record(run_id="R-4", verification_status="VERIFIED",
                                  independent_verdict="")) == "unknown"
    # The transcript scope keeps the answer correctness unknown without a judge.
    transcript = ScoringProtocol(version="scoring-v1", scope="transcript")
    assert transcript.judge(unknown) == "unknown"


def _store_with_events(tmp_path, events):
    """A store that holds the given (event type, payload) pairs of one run."""
    from ctf_harness.service.run_service import RunService

    settings = Settings.load()
    settings.home = tmp_path
    service = RunService(settings, recover=False)
    store = service.store()
    store.register_task(challenge_id="c1", title="t", challenge_digest="d",
                        profile_ref="base", source_kind="local_dir",
                        source_ref="challs/rsa-basic", network_profile="offline")
    task = store.list_tasks()[0]
    store.begin_run("R-verdict", task["task_id"], {}, "c1", "qwen3-14b", "real_model")
    for event_type, payload in events:
        store.append_event("R-verdict", event_type, payload)
    return service, store


def _validation_store(tmp_path, payloads):
    """A store that holds the given validation.recorded payloads."""
    from ctf_harness.models.events import EventType

    return _store_with_events(
        tmp_path, [(EventType.validation_recorded, payload) for payload in payloads])


class _CappedStore:
    """The store as the evaluation reads it: the events come in capped pieces.

    The general read of the events of a run is a slice of its first events, and
    the read of the validation events comes page by page. A verdict that sits
    behind either cap is only found when the pages are read one after the other.
    """

    def __init__(self, store, slice_cap=2, page_cap=1):
        self._store = store
        self._slice_cap = slice_cap
        self._page_cap = page_cap

    def __getattr__(self, name):
        return getattr(self._store, name)

    def events(self, run_id, after_seq=0, limit=200, min_level=None, types=None):
        rows = self._store.events(run_id, after_seq, limit, min_level=min_level, types=types)
        if types is None:
            return rows[:self._slice_cap]
        return rows[:self._page_cap]


@pytest.mark.p1
def test_a_format_rejection_is_never_an_independent_verdict(tmp_path):
    """The shape check does not judge the answer, neither now nor in the old rows."""
    service, store = _validation_store(tmp_path, [
        # The current event: the format pre-check says what it is.
        {"validation_id": "FV-001", "kind": "format", "verdict": "REJECTED",
         "candidate_hash": "sha256:aa", "validator_ref": "local:c1",
         "validator_version": "v1", "format_rejections": 1},
        # A legacy row: the format rejection was written as an independent one.
        {"validation_id": "FV-002", "kind": "independent", "verdict": "REJECTED",
         "candidate_hash": "sha256:bb", "validator_ref": "local:c1",
         "validator_version": "v1", "format_rejections": 2},
    ])
    try:
        record = record_from_store(store, "R-verdict")
        assert record.independent_verdict == ""
        metrics = compute_metrics([record])
        assert metrics["independent_verdict_coverage"] == 0.0
        assert metrics["conditional_accuracy"] is None
        assert metrics["scored"] == {"accepted": 0, "rejected": 0, "unknown": 1}
    finally:
        service.close()


@pytest.mark.p1
def test_a_real_independent_acceptance_is_read_from_the_store(tmp_path):
    service, store = _validation_store(tmp_path, [
        {"validation_id": "FV-001", "kind": "independent", "verdict": "VERIFIED",
         "candidate_hash": "sha256:aa", "validator_ref": "local:c1",
         "validator_version": "v1", "first_seen_attempt_id": "T-001"},
    ])
    try:
        record = record_from_store(store, "R-verdict")
        assert record.independent_verdict == "VERIFIED"
        metrics = compute_metrics([record])
        assert metrics["independent_verdict_coverage"] == 1.0
        assert metrics["conditional_accuracy"] == 1.0
        assert metrics["task_success_rate"] == 1.0
        assert metrics["scored"] == {"accepted": 1, "rejected": 0, "unknown": 0}
    finally:
        service.close()


@pytest.mark.p1
def test_a_real_independent_rejection_is_read_from_the_store(tmp_path):
    service, store = _validation_store(tmp_path, [
        {"validation_id": "FV-001", "kind": "independent", "verdict": "REJECTED",
         "candidate_hash": "sha256:aa", "validator_ref": "local:c1",
         "validator_version": "v1"},
    ])
    try:
        record = record_from_store(store, "R-verdict")
        assert record.independent_verdict == "REJECTED"
        metrics = compute_metrics([record])
        assert metrics["independent_verdict_coverage"] == 1.0
        assert metrics["conditional_accuracy"] == 0.0
        assert metrics["task_success_rate"] == 0.0
        assert metrics["scored"] == {"accepted": 0, "rejected": 1, "unknown": 0}
    finally:
        service.close()


@pytest.mark.p1
def test_a_verdict_without_its_evidence_is_not_counted(tmp_path):
    """Without the candidate, the validator and its version there is no verdict."""
    service, store = _validation_store(tmp_path, [
        # No validator version: the judgement cannot be attributed.
        {"validation_id": "FV-001", "kind": "independent", "verdict": "VERIFIED",
         "candidate_hash": "sha256:aa", "validator_ref": "local:c1"},
        # No verdict at all.
        {"validation_id": "FV-002", "kind": "independent", "verdict": "unavailable",
         "candidate_hash": "sha256:bb", "validator_ref": "local:c1",
         "validator_version": "v1"},
    ])
    try:
        record = record_from_store(store, "R-verdict")
        assert record.independent_verdict == ""
        metrics = compute_metrics([record])
        assert metrics["independent_verdict_coverage"] == 0.0
        assert metrics["conditional_accuracy"] is None
    finally:
        service.close()


@pytest.mark.p1
def test_a_rejudgement_after_the_fact_is_not_the_runs_own_verdict(tmp_path):
    """A later judgement is a new fact, not the verdict of the run."""
    service, store = _validation_store(tmp_path, [
        {"validation_id": "RV-R-verdict-1", "kind": "revalidation", "verdict": "accepted",
         "candidate_hash": "sha256:aa", "validator_version": "v1", "trace": "rejudged"},
    ])
    try:
        record = record_from_store(store, "R-verdict")
        assert record.independent_verdict == ""
    finally:
        service.close()


@pytest.mark.p1
def test_a_validation_of_another_run_is_not_this_runs_verdict():
    from ctf_harness.evaluation.records import independent_verdict_from_events

    event = {"run_id": "R-other", "event_type": "validation.recorded",
             "data": {"kind": "independent", "verdict": "VERIFIED",
                      "candidate_hash": "sha256:aa", "validator_ref": "local:c1",
                      "validator_version": "v1"}}
    assert independent_verdict_from_events([event], "R-verdict") == ""
    assert independent_verdict_from_events([event], "R-other") == "VERIFIED"


@pytest.mark.p1
def test_a_verdict_recorded_late_is_still_the_verdict_of_the_run(tmp_path):
    """The verdict sits behind the slice of the first events: it is still read."""
    from ctf_harness.models.events import EventType

    service, store = _store_with_events(tmp_path, [
        (EventType.model_requested, {"turn_id": "T-001"}),
        (EventType.model_responded, {"turn_id": "T-001"}),
        # The verdict came late, behind the events the general read returns.
        (EventType.validation_recorded,
         {"validation_id": "FV-001", "kind": "independent", "verdict": "VERIFIED",
          "candidate_hash": "sha256:aa", "validator_ref": "local:c1",
          "validator_version": "v1"}),
    ])
    try:
        record = record_from_store(_CappedStore(store, slice_cap=2, page_cap=1), "R-verdict")
        assert record.independent_verdict == "VERIFIED"
        metrics = compute_metrics([record])
        assert metrics["independent_verdict_coverage"] == 1.0
        assert metrics["conditional_accuracy"] == 1.0
    finally:
        service.close()


@pytest.mark.p1
def test_the_validation_events_are_read_page_by_page(tmp_path):
    """A verdict behind the first page of validations is still the verdict."""
    from ctf_harness.models.events import EventType

    service, store = _store_with_events(tmp_path, [
        (EventType.validation_recorded,
         {"validation_id": "FV-001", "kind": "independent", "verdict": "REJECTED",
          "candidate_hash": "sha256:aa", "validator_ref": "local:c1",
          "validator_version": "v1"}),
        (EventType.validation_recorded,
         {"validation_id": "FV-002", "kind": "independent", "verdict": "VERIFIED",
          "candidate_hash": "sha256:bb", "validator_ref": "local:c1",
          "validator_version": "v1"}),
    ])
    try:
        record = record_from_store(_CappedStore(store, slice_cap=1, page_cap=1), "R-verdict")
        assert record.independent_verdict == "VERIFIED"
    finally:
        service.close()


@pytest.mark.p1
def test_a_format_binding_is_never_an_independent_verdict(tmp_path):
    """A shape binding checks the shape; it never judges the answer."""
    service, store = _validation_store(tmp_path, [
        {"validation_id": "FV-001", "kind": "independent", "verdict": "VERIFIED",
         "candidate_hash": "sha256:aa", "validator_ref": "format:c1",
         "validator_version": "v1"},
    ])
    try:
        record = record_from_store(store, "R-verdict")
        assert record.independent_verdict == ""
        metrics = compute_metrics([record])
        assert metrics["independent_verdict_coverage"] == 0.0
        assert metrics["conditional_accuracy"] is None
    finally:
        service.close()


@pytest.mark.p1
def test_a_replacement_run_is_linked_to_its_slot(service, monkeypatch):
    """A rerun creates a new run; the original slot and run stay untouched."""
    from ctf_harness.service.evaluation_service import EvaluationService

    settings = service.settings
    original_config = settings.build_effective_config

    def configured(*args, **kwargs):
        return original_config(*args, **kwargs).with_overrides(credentials="configured")

    monkeypatch.setattr(settings, "build_effective_config", configured)
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    evaluation = EvaluationService(service)
    batch = evaluation.create_batch("stage-a", {"model": "mock"}, [task["task_id"]], repeats=1)
    slots = evaluation.slots(batch.batch_id)
    assert len(slots) == 1
    original_run = slots[0]["run_id"]
    assert original_run

    replacement = evaluation.replace_slot(batch.batch_id, slots[0]["slot_id"], task["task_id"])
    assert replacement["replacement_for"] == slots[0]["slot_id"]
    assert replacement["run_id"] != original_run
    # The original slot still points at the original run.
    again = evaluation.slots(batch.batch_id)
    original_slot = next(slot for slot in again if slot["slot_id"] == slots[0]["slot_id"])
    assert original_slot["run_id"] == original_run
    assert any(slot["replacement_for"] == slots[0]["slot_id"] for slot in again)


@pytest.mark.p1
def test_an_old_event_without_fields_stays_unknown(tmp_path):
    """A legacy event without the new fields must not be counted as compliant."""
    from ctf_harness.models.events import EventType
    from ctf_harness.service.run_service import RunService

    settings = Settings.load()
    settings.home = tmp_path
    service = RunService(settings, recover=False)
    try:
        store = service.store()
        store.register_task(challenge_id="c1", title="t", challenge_digest="d",
                            profile_ref="base", source_kind="local_dir",
                            source_ref="/tmp/chall", network_profile="offline")
        task = store.list_tasks()[0]
        store.begin_run("R-old", task["task_id"], {}, "c1", "qwen3-14b", "real_model")
        store.append_event("R-old", EventType.model_requested, {"turn_id": "T-001"})
        store.append_event("R-old", EventType.model_responded, {"turn_id": "T-001"})
        # The old row carries neither parse_status nor a payload key.
        record = record_from_store(store, "R-old")
        assert record.responses_needing_action == 1
        assert record.first_valid_actions == 0, "a missing field is not a compliance"
        metrics = compute_metrics([record])
        # The turn had an output but no compliance evidence: it counts as not compliant.
        assert metrics["structured_output_compliance"] == 0.0
        assert metrics["scored"] == {"accepted": 0, "rejected": 0, "unknown": 1}
    finally:
        service.close()


@pytest.mark.p1
def test_the_batch_is_only_finished_when_every_slot_is_terminal(service, monkeypatch):
    """A batch with an open slot is still running."""
    from ctf_harness.service.evaluation_service import EvaluationService

    settings = service.settings
    original_config = settings.build_effective_config

    def configured(*args, **kwargs):
        return original_config(*args, **kwargs).with_overrides(credentials="configured")

    monkeypatch.setattr(settings, "build_effective_config", configured)
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    evaluation = EvaluationService(service)
    batch = evaluation.create_batch("stage-a", {"model": "mock"}, [task["task_id"]], repeats=2)
    slots = evaluation.slots(batch.batch_id)
    assert len(slots) == 2
    # While a slot is still running the batch is running.
    assert evaluation.batch_status(batch.batch_id) == "running"
    store = service.store("real_model")
    for slot in slots:
        store.update_evaluation_slot(batch.batch_id, slot["slot_id"], slot_status="completed")
    assert evaluation.batch_status(batch.batch_id) == "completed"
    store.update_evaluation_slot(batch.batch_id, slots[0]["slot_id"], slot_status="failed")
    assert evaluation.batch_status(batch.batch_id) == "completed_with_errors"
