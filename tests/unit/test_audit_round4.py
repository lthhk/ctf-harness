"""Regression tests for the fourth audit round (config / api / verify / service).

Each test names the defect it pins down, so a later change that reintroduces it
fails here instead of in a real run.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ctf_harness.api.app import create_app
from ctf_harness.api.sse import normalize_event
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.service import InvalidArgument, RunService
from ctf_harness.verify.flag_validator import ValidatorUnavailable
from ctf_harness.verify.natas_validator import NatasCredentialValidator

MOCK_SCRIPT = PROJECT_ROOT / "tests" / "fixtures" / "mock_rsa_sequence.jsonl"


# ---------- config: the mock entry and unknown profiles ----------

def test_mock_entry_is_a_model_and_the_script_resolves():
    """`mock:` used to be a null key with its fields as siblings of `models:`."""
    settings = Settings.load()
    assert settings.model_config("mock")["backend"] == "mock"
    assert settings.mock_script_path() == MOCK_SCRIPT
    assert settings.build_effective_config("mock").backend == "mock"


def test_unknown_model_profile_is_rejected_not_silently_used():
    settings = Settings.load()
    with pytest.raises(ValueError, match="unknown model profile"):
        settings.build_effective_config("qwen3-14b-typo")


def test_unknown_budget_profile_is_rejected_not_silently_downgraded():
    settings = Settings.load()
    with pytest.raises(ValueError, match="unknown budget profile"):
        settings.budget_profile("rnage")  # a typo must not buy the 60-call budget


def test_create_run_rejects_an_unknown_profile_with_422(tmp_path, monkeypatch):
    monkeypatch.setenv("CTF_HARNESS_HOME", str(tmp_path))
    service = RunService(Settings.load(), recover=False)
    try:
        task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
        with pytest.raises(InvalidArgument):
            service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT,
                               model_profile="nope")
        with pytest.raises(InvalidArgument):
            service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT,
                               budget_profile="nope")
    finally:
        service.close()


# ---------- api: the event contract and the SPA fallback ----------

def test_a_repository_row_is_served_under_the_contract_names():
    """The store names them `payload`/`time`; the console reads `data`/`timestamp`."""
    row = {"seq": 7, "event_type": "tool.started", "level": "L1", "time": "2026-12-04T00:00:00+00:00",
           "payload": {"tool": "workspace.list"}, "hash": "abc", "prev_hash": "def"}
    event = normalize_event(row)
    assert event["data"] == {"tool": "workspace.list"}
    assert event["timestamp"] == "2026-12-04T00:00:00+00:00"
    assert "payload" not in event and "hash" not in event
    # An in-memory event that already uses the contract names is unchanged.
    assert normalize_event({"seq": 1, "data": {"a": 1}, "timestamp": "t"})["data"] == {"a": 1}


def test_the_event_page_carries_payloads(tmp_path, monkeypatch):
    monkeypatch.setenv("CTF_HARNESS_HOME", str(tmp_path))
    app = create_app(Settings.load())
    with TestClient(app) as client:
        service: RunService = client.app.state.service
        task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
        snap, _ = service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
        service.wait(snap["run_id"], timeout=30)
        page = client.get(f"/api/v1/runs/{snap['run_id']}/events?limit=50").json()
        assert page["items"], "a finished run has events"
        assert all(item["timestamp"] for item in page["items"])
        assert any(item["data"] for item in page["items"]), "no event carried a payload"


def test_the_spa_fallback_cannot_read_outside_web_dist(tmp_path, monkeypatch):
    monkeypatch.setenv("CTF_HARNESS_HOME", str(tmp_path))
    app = create_app(Settings.load())
    dist = PROJECT_ROOT / "web" / "dist"
    if not (dist / "index.html").is_file():
        pytest.skip("no built console in this checkout")
    with TestClient(app) as client:
        for path in ("/..%2f..%2fetc%2fpasswd", "/%2e%2e/pyproject.toml"):
            response = client.get(path)
            assert response.status_code == 200
            assert "root:" not in response.text
            assert "ctf-harness" not in response.text[:200] or response.text.lstrip().startswith("<")


# ---------- verify: an unreachable judge is not a wrong answer ----------

def test_an_unreachable_natas_level_leaves_the_candidate_unjudged():
    validator = NatasCredentialValidator(host_template="http://127.0.0.1:9/{level}", timeout=1.0)
    with pytest.raises(ValidatorUnavailable):
        validator.validate("A" * 32, "natas:6", "R-test")


def test_a_5xx_answer_is_not_a_wrong_answer(monkeypatch):
    import urllib.error
    import urllib.request

    def _raise(request, timeout=None):
        raise urllib.error.HTTPError(request.full_url, 503, "busy", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", _raise)
    validator = NatasCredentialValidator()
    with pytest.raises(ValidatorUnavailable):
        validator.validate("A" * 32, "natas:6", "R-test")
