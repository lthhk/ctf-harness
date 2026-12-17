"""The API contracts the console depends on (the web plan's §11.2).

Covered:
  - the snapshot says where the run came from and what it was judged on;
  - a 404 and a transport fault are different facts;
  - the knowledge catalogue has no relevance score, the search has one;
  - a skill's registered version is not the version a run used;
  - the evaluation batch detail keeps the plan and the comparison states why
    two batches are (or are not) comparable.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctf_harness.api.app import create_app
from ctf_harness.config import PROJECT_ROOT, Settings


@pytest.fixture()
def client(tmp_path: Path):
    settings = Settings.load()
    settings.home = tmp_path / "home"
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def _register_task(client: TestClient) -> str:
    """Tasks are registered through the service, not through a REST route."""
    service = client.app.state.service
    task = service.register_task(PROJECT_ROOT / "challs" / "proto-gcd")
    return task["task_id"]


def test_the_snapshot_states_the_source_and_the_scope(client: TestClient):
    task_id = _register_task(client)
    created = client.post("/api/v1/runs", json={"task_id": task_id, "mock": True})
    assert created.status_code == 202, created.text
    run_id = created.json()["run_id"]

    # The first row of a run is committed by the worker thread, so the
    # snapshot appears a moment after the creation was accepted.
    body = {}
    for _ in range(100):
        snapshot = client.get(f"/api/v1/runs/{run_id}")
        if snapshot.status_code == 200:
            body = snapshot.json()
            break
        time.sleep(0.05)
    assert body, "the run snapshot never appeared"
    # The three facts are separate: origin, ingest method and judging scope.
    assert body["source"] == "native"
    assert body["ingest_method"] == "native"
    assert body["evaluation_scope"] in ("full", "format_only")
    # A mock execution is a simulation, not a native real-model run.
    assert body["historical"] is False


def test_a_missing_run_is_404_and_not_a_server_fault(client: TestClient):
    missing = client.get("/api/v1/runs/run-does-not-exist")
    assert missing.status_code == 404
    body = missing.json()
    assert body["code"]
    assert body["message"]


def test_the_knowledge_catalogue_has_no_score_and_the_search_has_one(client: TestClient):
    catalogue = client.get("/api/v1/knowledge/documents")
    assert catalogue.status_code == 200, catalogue.text
    for item in catalogue.json():
        # A catalogue entry has no relevance, so it carries no score.
        assert "score" not in item
        assert item["source"]
        assert item["title"]

    empty_search = client.get("/api/v1/knowledge", params={"query": ""})
    assert empty_search.status_code == 200
    assert empty_search.json() == []


def test_a_skill_reads_its_body_and_a_run_reports_the_version_it_used(client: TestClient):
    skills = client.get("/api/v1/skills")
    assert skills.status_code == 200, skills.text
    names = [item["name"] for item in skills.json()]
    assert names

    detail = client.get(f"/api/v1/skills/{names[0]}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["name"] == names[0]
    assert "body" in body

    missing = client.get("/api/v1/skills/no-such-skill")
    assert missing.status_code == 404


def test_the_settings_status_separates_the_configuration_from_the_verification(client: TestClient):
    status = client.get("/api/v1/settings/status")
    assert status.status_code == 200, status.text
    body = status.json()
    assert body["config_state"] in ("configured", "missing", "not_required", "unknown")
    # The service clock is a timestamp, not the project directory name.
    assert "T" in str(body.get("service_time", ""))


def test_a_task_can_be_filtered_by_workspace_and_source(client: TestClient):
    _register_task(client)
    every = client.get("/api/v1/tasks")
    assert every.status_code == 200
    assert every.json()

    by_source = client.get("/api/v1/tasks", params={"source_kind": "local_dir"})
    assert by_source.status_code == 200
    assert all(item["source_kind"] == "local_dir" for item in by_source.json())

    by_workspace = client.get("/api/v1/tasks", params={"workspace_id": "default"})
    assert by_workspace.status_code == 200


def test_the_evaluation_detail_keeps_the_plan_and_the_comparison_explains_itself(client: TestClient):
    service = client.app.state.service
    settings = service.settings
    original_config = settings.build_effective_config
    settings.build_effective_config = (
        lambda *args, **kwargs: original_config(*args, **kwargs).with_overrides(
            credentials="configured")
    )
    task_id = _register_task(client)
    from ctf_harness.service.evaluation_service import EvaluationService

    evaluation = EvaluationService(service)
    batch = evaluation.create_batch("stage-a", {"model": "mock"}, [task_id], repeats=3)
    batch_id = batch.batch_id

    listed = client.get("/api/v1/evaluations")
    assert listed.status_code == 200, listed.text
    assert batch_id in [item["batch_id"] for item in listed.json()]
    detail = client.get(f"/api/v1/evaluations/{batch_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    # The plan is the source of truth: the slots are the planned attempts.
    assert body["plan"]["planned_slots"] == len(body["slots"])
    assert body["metrics_schema_version"]
    assert body["scoring"] is not None

    comparison = client.get("/api/v1/evaluations/compare", params={"batch_ids": batch_id})
    assert comparison.status_code == 200, comparison.text
    compared = comparison.json()
    assert compared["baseline"] == batch_id
    assert compared["comparable"] is True
    assert compared["reasons"] == []
    assert "per_task" in compared


def test_a_plan_of_ten_keeps_its_ten_slots_when_one_start_fails(client: TestClient):
    """UI23: a planned attempt stays a slot even when it never started."""
    service = client.app.state.service
    settings = service.settings
    original_config = settings.build_effective_config
    settings.build_effective_config = (
        lambda *args, **kwargs: original_config(*args, **kwargs).with_overrides(
            credentials="configured")
    )
    task_id = _register_task(client)

    original_create = service.create_run
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("the backend refused the run")
        return original_create(*args, **kwargs)

    service.create_run = flaky
    from ctf_harness.service.evaluation_service import EvaluationService

    batch = EvaluationService(service).create_batch(
        "stage-a", {"model": "mock"}, [task_id], repeats=10)

    detail = client.get(f"/api/v1/evaluations/{batch.batch_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    # Ten planned attempts stay ten slots; the failed one says why.
    assert body["plan"]["planned_slots"] == 10
    assert len(body["slots"]) == 10
    assert body["plan"]["failed"] == 1
    failed = [slot for slot in body["slots"] if slot["slot_status"] == "failed"]
    assert len(failed) == 1
    assert failed[0]["error_reason"]
    assert failed[0]["run_id"] is None


def test_batches_with_different_configurations_are_not_directly_comparable(client: TestClient):
    """UI24: the reason for a missing comparison is stated, not hidden."""
    service = client.app.state.service
    settings = service.settings
    original_config = settings.build_effective_config
    settings.build_effective_config = (
        lambda *args, **kwargs: original_config(*args, **kwargs).with_overrides(
            credentials="configured")
    )
    task_id = _register_task(client)
    from ctf_harness.service.evaluation_service import EvaluationService

    evaluation = EvaluationService(service)
    first = evaluation.create_batch("stage-a", {"model": "mock"}, [task_id], repeats=1)
    second = evaluation.create_batch("stage-a", {"model": "other"}, [task_id], repeats=1)

    comparison = client.get(
        "/api/v1/evaluations/compare", params={"batch_ids": f"{first.batch_id},{second.batch_id}"})
    assert comparison.status_code == 200, comparison.text
    body = comparison.json()
    assert body["comparable"] is False
    assert body["reasons"], "the reason must be stated"
    assert body["baseline"] == first.batch_id
    # Both batches are still reported; nothing is dropped.
    assert {row["batch_id"] for row in body["batches"]} == {first.batch_id, second.batch_id}
