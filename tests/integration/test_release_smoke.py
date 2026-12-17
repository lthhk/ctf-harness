"""Release smoke: the CLI and the API work together after installation (design doc §14).

This is the end-to-end check a fresh installation has to pass: register a task,
run it with the mock backend, import the history, serve the console, and read
the result back through the API.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctf_harness.config import PROJECT_ROOT

MOCK_SCRIPT = PROJECT_ROOT / "tests" / "fixtures" / "mock_rsa_sequence.jsonl"


def _cli(*args: str, home: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["CTF_HARNESS_HOME"] = str(home)
    return subprocess.run([sys.executable, "-m", "ctf_harness.cli", *args],
                          capture_output=True, text=True, env=env, timeout=180, cwd=PROJECT_ROOT)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CTF_HARNESS_HOME", str(tmp_path))
    return tmp_path


def test_the_cli_is_installed_and_answers(home):
    result = _cli("--help", home=home)
    assert result.returncode == 0
    for command in ("solve", "serve", "runs", "import-legacy", "register-task", "eval"):
        assert command in result.stdout


def test_registering_a_task_then_running_it_with_the_mock(home):
    registered = _cli("register-task", "challs/rsa-basic", home=home)
    assert registered.returncode == 0, registered.stderr
    task_id = registered.stdout.split("task_id:")[1].split()[0]

    solved = _cli("solve", "challs/rsa-basic", "--mock", home=home)
    assert solved.returncode == 0, solved.stderr
    assert "SUCCEEDED" in solved.stdout or "SUCCEEDED" in solved.stderr

    listed = _cli("runs", "--limit", "10", home=home)
    assert listed.returncode == 0
    # A mock run is a test record: it never appears in the formal run list.
    assert "total: 0" in listed.stdout


def _legacy_corpus(root: Path) -> Path:
    """A small history corpus: two complete records, two without a terminal
    state and one mock execution.

    The corpus is built by the test: the repository's own run records are
    prunable data, and a test must not depend on what the operator kept.
    """
    root.mkdir(parents=True, exist_ok=True)
    for run_id, complete in (("R-1", True), ("R-2", True), ("R-3", False), ("R-4", False)):
        run_dir = root / run_id
        run_dir.mkdir()
        (run_dir / "run_manifest.json").write_text(json.dumps({
            "run_id": run_id, "challenge_id": "XBEN-005-24", "model_id": "Qwen/Qwen3-14B",
            "backend_name": "openai-compatible", "created_at": "2026-11-25T10:00:00+08:00"}),
            encoding="utf-8")
        lines = [{"event_id": f"EVT-{i:04d}", "run_id": run_id, "seq": i,
                  "event_type": "model.responded", "data": {"request_id": f"{run_id}-req-{i}"},
                  "call_state": None, "prev_hash": "0" * 64, "hash": "f" * 64,
                  "timestamp": "2026-11-25T10:00:00+08:00"} for i in range(1, 4)]
        if complete:
            lines.append({"event_id": "EVT-0004", "run_id": run_id, "seq": 4,
                          "event_type": "run.finished", "data": {"status": "EXHAUSTED"},
                          "call_state": None, "prev_hash": "f" * 64, "hash": "e" * 64,
                          "timestamp": "2026-11-25T10:00:00+08:00"})
            (run_dir / "state.json").write_text(json.dumps({
                "run_id": run_id, "status": "EXHAUSTED", "flag_status": "accepted",
                "failure_reason": "max_steps_reached", "budget": {"tokens_used": 1234},
                "updated_at": "2026-11-25T10:06:00+08:00"}), encoding="utf-8")
        (run_dir / "events.jsonl").write_text(
            "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    mock_dir = root / "R-mock"
    mock_dir.mkdir()
    (mock_dir / "run_manifest.json").write_text(json.dumps({
        "run_id": "R-mock", "backend_name": "mock"}), encoding="utf-8")
    return root


def test_the_legacy_import_is_idempotent(home):
    corpus = _legacy_corpus(home / "corpus")
    first = _cli("import-legacy", "--runs-root", str(corpus), home=home)
    assert first.returncode == 0, first.stderr
    assert "imported=2" in first.stdout and "events=8" in first.stdout
    assert "missing_terminal=2" in first.stdout
    assert "test_excluded=1" in first.stdout and "unconfirmed=0" in first.stdout

    second = _cli("import-legacy", "--runs-root", str(corpus), home=home)
    assert second.returncode == 0
    assert "imported=0" in second.stdout and "unchanged=2" in second.stdout


def test_the_api_serves_the_console_over_the_imported_history(home):
    from ctf_harness.api.app import create_app
    from ctf_harness.config import Settings

    corpus = _legacy_corpus(home / "corpus")
    imported = _cli("import-legacy", "--runs-root", str(corpus), home=home)
    assert imported.returncode == 0

    app = create_app(Settings.load())
    with TestClient(app) as client:
        runs = client.get("/api/v1/runs").json()
        assert runs["total"] == 2, "the two complete historical runs must be visible"
        for item in runs["items"]:
            assert item["historical"] is True
            assert item["verification_status"] != "VERIFIED", \
                "a legacy 'accepted' must never be mapped to VERIFIED"
        run_id = runs["items"][0]["run_id"]
        events = client.get(f"/api/v1/runs/{run_id}/events").json()
        assert events["items"], "the imported history keeps its events"
        assert client.get(f"/api/v1/runs/{run_id}/model-calls").status_code == 200
        assert client.get("/api/v1/settings/status").json()["model_configured"] is False


def test_the_api_refuses_to_create_a_real_run_without_a_model(home):
    from ctf_harness.api.app import create_app
    from ctf_harness.config import Settings

    app = create_app(Settings.load())
    with TestClient(app) as client:
        response = client.post("/api/v1/runs", json={"task_id": "T-unknown"})
        assert response.status_code == 404
        body = response.json()
        assert set(body) == {"code", "message", "request_id"}
