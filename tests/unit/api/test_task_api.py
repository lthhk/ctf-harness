"""The task registry over HTTP: the template, the import, the delete, the queue."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from ctf_harness.api.app import create_app
from ctf_harness.config import Settings

CATALOG = {
    "version": 1,
    "mode": "natas",
    "tasks": [
        {"id": "alpha", "url": "http://alpha.example/", "username": "u", "password": "p",
         "next_level": 1, "goal": "g"},
    ],
}


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CTF_HARNESS_HOME", str(tmp_path))
    app = create_app(Settings.load())
    with TestClient(app) as client:
        yield client


def test_the_template_is_served(client):
    response = client.get("/api/v1/tasks/template")
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] in ("natas", "blackbox", "range")
    assert body["tasks"][0]["id"]
    # One template carries the fields of every mode.
    task = body["tasks"][0]
    for field in ("url", "username", "password", "next_level", "entry", "objective",
                  "deliverable", "goal"):
        assert field in task


def test_an_uploaded_task_file_registers_its_tasks(client):
    response = client.post("/api/v1/tasks/import",
                            json={"content": json.dumps(CATALOG), "filename": "tasks.json"})
    assert response.status_code == 200
    body = response.json()
    assert body["registered"] == 1 and body["failed"] == 0
    tasks = client.get("/api/v1/tasks").json()
    assert [t["challenge_id"] for t in tasks] == ["alpha"]


def test_a_task_file_that_breaks_the_rules_is_refused(client):
    response = client.post("/api/v1/tasks/import", json={"content": "{oops"})
    assert response.status_code == 422
    assert "not valid JSON" in response.json()["message"]


def test_a_task_can_be_created_and_deleted(client, tmp_path):
    path = tmp_path / "tasks.json"
    path.write_text(json.dumps(CATALOG), encoding="utf-8")
    response = client.post("/api/v1/tasks", json={"source_kind": "catalog",
                                                  "source_ref": str(path),
                                                  "challenge_id": "alpha"})
    assert response.status_code == 201
    task_id = response.json()["task_id"]
    assert [t["task_id"] for t in client.get("/api/v1/tasks").json()] == [task_id]

    deleted = client.delete(f"/api/v1/tasks/{task_id}")
    assert deleted.status_code == 200
    assert client.get("/api/v1/tasks").json() == []


def test_deleting_a_task_that_is_not_there_is_404(client):
    response = client.delete("/api/v1/tasks/T-nope")
    assert response.status_code == 404


def test_the_queue_reports_its_configuration(client):
    body = client.get("/api/v1/task-queue").json()
    assert body["status"] == "idle"
    assert body["config"]["enabled"] is True
    assert body["config"]["max_tasks"] >= 1


def test_the_queue_needs_at_least_one_task(client):
    response = client.post("/api/v1/task-queue", json={"task_ids": []})
    assert response.status_code == 422
