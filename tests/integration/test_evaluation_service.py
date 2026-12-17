"""T25: evaluation batches and repository-backed metrics (design doc §10)."""
from __future__ import annotations

import pytest

from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.service import RunService, Unavailable
from ctf_harness.service.evaluation_service import EvaluationService, config_digest


@pytest.fixture
def service():
    svc = RunService(Settings.load(), recover=False)
    yield svc
    svc.close()


def test_a_batch_without_a_real_model_backend_is_unavailable(service):
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    evaluation = EvaluationService(service)
    with pytest.raises(Unavailable):
        evaluation.create_batch("stage-a", {"model": "qwen3-14b"}, [task["task_id"]], repeats=1)


def test_the_config_digest_freezes_the_experiment_config():
    a = config_digest({"model": "qwen3-14b", "thinking": True})
    b = config_digest({"thinking": True, "model": "qwen3-14b"})
    c = config_digest({"model": "qwen3-14b", "thinking": False})
    assert a == b, "the digest must not depend on key order"
    assert a != c, "a different configuration must have a different digest"


def test_metrics_are_computed_from_the_repository(service):
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    mock_script = PROJECT_ROOT / "tests" / "fixtures" / "mock_rsa_sequence.jsonl"
    snap, _ = service.create_run(task["task_id"], mock=True, mock_script=mock_script)
    final = service.wait(snap["run_id"], timeout=30)
    assert final["status"] == "SUCCEEDED" and final["verification_status"] == "VERIFIED"

    evaluation = EvaluationService(service)
    test_store = service.store("test")
    record = evaluation.record(test_store, snap["run_id"])
    assert record.execution_origin == "test" and record.interaction == "autonomous"
    assert record.verification_status == "VERIFIED"
    assert record.model_requests >= 1 and record.tool_calls >= 1
    assert record.chain_valid is True

    # A mock run is never counted as a real-model result.
    metrics = evaluation.metrics(batch_id=None)
    assert metrics["runs"] == 0
    assert metrics["excluded_runs"]["mock"] == 0, "the formal repository holds no runs"

    # In the test repository the same run is visible, but still not a real-model result.
    test_metrics = evaluation.metrics(test=True)
    assert test_metrics["runs"] == 0
    assert test_metrics["excluded_runs"]["mock"] == 1
    assert test_metrics["non_real_runs"]["mock"]["verified"] == 1


def test_a_batch_row_records_its_members_and_frozen_config(service):
    evaluation = EvaluationService(service)
    store = service.store("real_model")
    # A member must be an existing run: the batch cannot claim a run that does not exist.
    with pytest.raises(Exception):
        store.create_evaluation_batch("B-0", "stage-a", "sha256:x", "running", ["R-missing"])
    store.create_evaluation_batch("B-1", "stage-a", "sha256:abc", "running", [])
    batch = evaluation.batch("B-1")
    assert batch.member_run_ids == []
    assert batch.frozen_config_digest == "sha256:abc"
    assert batch.status == "running"

    store.finish_evaluation_batch("B-1", "finished")
    assert evaluation.batch("B-1").status == "finished"
    assert any(b["batch_id"] == "B-1" for b in evaluation.batches())


def test_an_unknown_batch_is_not_found(service):
    evaluation = EvaluationService(service)
    from ctf_harness.service import NotFound

    with pytest.raises(NotFound):
        evaluation.batch("B-does-not-exist")
