"""T21: the /api/v1 contract (design doc §11.4).

The API is a thin shell over the RunService: idempotent creation, the documented
error mapping (404/409/422/503), and no fabricated data.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctf_harness.api.app import create_app
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.service import RunService

MOCK_SCRIPT = PROJECT_ROOT / "tests" / "fixtures" / "mock_rsa_sequence.jsonl"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CTF_HARNESS_HOME", str(tmp_path))
    app = create_app(Settings.load())
    with TestClient(app) as client:
        yield client


def test_empty_console_shows_empty_data_not_demo_runs(client):
    assert client.get("/api/v1/workspaces").json() == []
    assert client.get("/api/v1/tasks").json() == []
    runs = client.get("/api/v1/runs").json()
    assert runs == {"items": [], "total": 0, "limit": 50, "offset": 0}


def test_unknown_run_is_404(client):
    response = client.get("/api/v1/runs/R-does-not-exist")
    assert response.status_code == 404
    body = response.json()
    assert body["code"] == "not_found" and "R-does-not-exist" in body["message"]


def test_unknown_task_is_404(client):
    response = client.post("/api/v1/runs", json={"task_id": "T-does-not-exist"})
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_invalid_body_is_422(client):
    response = client.post("/api/v1/runs", json={"task_id": "T-x", "unknown_field": 1})
    assert response.status_code == 422


def test_creating_a_real_run_without_a_model_is_503(client, tmp_path):
    """The service refuses to start an unconfigured real run; the API maps it to 503."""
    service = RunService(Settings.load(), recover=False)
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    service.close()
    response = client.post("/api/v1/runs", json={"task_id": task["task_id"]})
    assert response.status_code == 503
    assert response.json()["code"] == "model_not_configured"


def test_status_reports_that_the_model_is_not_configured(client):
    body = client.get("/api/v1/settings/status").json()
    assert body["model_configured"] is False
    assert body["executor_backend"] == "local-subprocess"
    assert body["runs"] == 0


def test_mock_runs_are_not_visible_in_the_run_list(client):
    """A Mock execution is a test record; it never appears in the formal run list."""
    service = client.app.state.service
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    snap, _ = service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    final = service.wait(snap["run_id"], timeout=30)
    assert final["status"] == "SUCCEEDED"
    assert client.get("/api/v1/runs").json()["total"] == 0


def test_events_are_paginated_by_seq(client):
    service = client.app.state.service
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    snap, _ = service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    service.wait(snap["run_id"], timeout=30)
    page = client.get(f"/api/v1/runs/{snap['run_id']}/events?after_seq=0&limit=5").json()
    assert len(page["items"]) == 5
    assert [e["seq"] for e in page["items"]] == [1, 2, 3, 4, 5]
    assert page["last_seq"] >= 5
    # Resuming after a seq returns only what follows it.
    tail = client.get(f"/api/v1/runs/{snap['run_id']}/events?after_seq=3&limit=5").json()
    assert all(e["seq"] > 3 for e in tail["items"])


def test_run_detail_endpoints_return_the_stored_rows(client):
    service = client.app.state.service
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    snap, _ = service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    service.wait(snap["run_id"], timeout=30)
    run_id = snap["run_id"]
    assert isinstance(client.get(f"/api/v1/runs/{run_id}/messages").json(), list)
    assert isinstance(client.get(f"/api/v1/runs/{run_id}/model-calls").json(), list)
    assert isinstance(client.get(f"/api/v1/runs/{run_id}/tool-calls").json(), list)
    assert isinstance(client.get(f"/api/v1/runs/{run_id}/artifacts").json(), list)
    assert isinstance(client.get(f"/api/v1/runs/{run_id}/validations").json(), list)
    assert isinstance(client.get(f"/api/v1/runs/{run_id}/todos").json(), list)
    assert isinstance(client.get(f"/api/v1/runs/{run_id}/notes").json(), list)


def test_snapshot_shape(client):
    service = client.app.state.service
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    snap, _ = service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    service.wait(snap["run_id"], timeout=30)
    body = client.get(f"/api/v1/runs/{snap['run_id']}").json()
    for key in ("run_id", "task_id", "status", "verification_status", "reason", "model_id",
                "usage", "todo_count", "revision", "last_seq", "created_at", "ended_at",
                "active", "historical"):
        assert key in body, key
    assert body["usage"]["requests"] >= 1
    assert body["historical"] is False


def test_cancel_of_a_finished_run_is_409(client):
    service = client.app.state.service
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    snap, _ = service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    service.wait(snap["run_id"], timeout=30)
    response = client.post(f"/api/v1/runs/{snap['run_id']}/cancel")
    assert response.status_code == 409
    # The status carries the class, the code carries the specific reason.
    assert response.json()["code"] == "run_not_active"


def test_idempotent_creation_by_request_id(client):
    """The same request_id returns the same run instead of starting a second one."""
    service = client.app.state.service
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    snap, created = service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT,
                                        request_id="req-1")
    service.wait(snap["run_id"], timeout=30)
    again, created_again = service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT,
                                               request_id="req-1")
    assert again["run_id"] == snap["run_id"] and created_again is False


def test_report_is_served_as_markdown(client):
    service = client.app.state.service
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    snap, _ = service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    service.wait(snap["run_id"], timeout=30)
    response = client.get(f"/api/v1/runs/{snap['run_id']}/report")
    assert response.status_code == 200
    assert "text/markdown" in response.headers["content-type"]


def test_unknown_section_or_run_is_404(client):
    service = client.app.state.service
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    snap, _ = service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    service.wait(snap["run_id"], timeout=30)
    assert client.get(f"/api/v1/runs/{snap['run_id']}/context/req-missing").status_code == 404
