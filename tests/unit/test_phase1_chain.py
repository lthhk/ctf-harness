"""The last level of a chain and the capabilities a task declares.

A chain of levels ends somewhere: the last level unlocks nothing, so the
judge has to ask the target itself whether the value is the one it printed.
And what a task's solution looks like (a blind extraction, a timing oracle)
is the task's own statement - the harness does not keep a list of level
numbers anywhere.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from ctf_harness.adapters.task_catalog import TaskCatalogAdapter
from ctf_harness.verify.natas_validator import NatasCredentialValidator

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _catalog(tmp_path: Path, task: dict) -> Path:
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({"version": 1, "mode": "natas", "tasks": [task]},
                                ensure_ascii=False), encoding="utf-8")
    return path


def _task(**overrides) -> dict:
    task = {"id": "natas34", "level": 34, "url": "http://natas34.example/",
            "username": "natas34", "password": "the-password-of-the-level",
            "goal": "把页面自己给出的那串原样输出"}
    task.update(overrides)
    return task


def test_the_last_level_of_a_chain_unlocks_nothing(tmp_path: Path):
    path = _catalog(tmp_path, _task())  # no next_level
    adapter = TaskCatalogAdapter(PROJECT_ROOT)
    catalog = adapter.load(path)
    loaded = adapter.to_loaded_challenge(catalog, adapter.find(catalog, "natas34"))
    assert loaded.spec.flag.validator_ref == "natas:last:34"
    assert "最后一关" in loaded.description_text
    # the credential the task hands to the agent is what the judge needs
    assert loaded.access == {"username": "natas34", "password": "the-password-of-the-level"}


def test_a_level_with_a_successor_keeps_the_old_contract(tmp_path: Path):
    path = _catalog(tmp_path, _task(level=20, next_level=21))
    adapter = TaskCatalogAdapter(PROJECT_ROOT)
    catalog = adapter.load(path)
    loaded = adapter.to_loaded_challenge(catalog, adapter.find(catalog, "natas34"))
    assert loaded.spec.flag.validator_ref == "natas:21"
    assert "natas21" in loaded.description_text


def test_capabilities_come_from_the_task_not_from_a_level_number(tmp_path: Path):
    path = _catalog(tmp_path, _task(level=15, next_level=16))
    adapter = TaskCatalogAdapter(PROJECT_ROOT)
    catalog = adapter.load(path)
    loaded = adapter.to_loaded_challenge(catalog, adapter.find(catalog, "natas34"))
    # level 15 used to switch a check on by number; now the task says so
    assert loaded.spec.capabilities.blind_extraction is False
    assert loaded.spec.capabilities.secret_len is None

    path = _catalog(tmp_path, _task(level=15, next_level=16, blind_extraction=True,
                                    secret_len=32))
    catalog = adapter.load(path)
    loaded = adapter.to_loaded_challenge(catalog, adapter.find(catalog, "natas34"))
    assert loaded.spec.capabilities.blind_extraction is True
    assert loaded.spec.capabilities.secret_len == 32


def _response(body: str, status: int = 200):
    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, *_a):
            return body.encode("utf-8")

        def getcode(self):
            return status

    return _Resp()


def test_the_last_level_judge_asks_the_target_itself(monkeypatch: pytest.MonkeyPatch):
    judge = NatasCredentialValidator(access={"username": "natas34", "password": "pw"})
    seen: dict = {}

    def fake_urlopen(request, timeout=None):
        seen["auth"] = request.headers.get("Authorization")
        return _response("<html>Access granted. The final password is FINALTOKEN</html>")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    verdict = judge.validate("FINALTOKEN", "natas:last:34", "R-test")
    assert verdict.status == "accepted"
    expected = base64.b64encode(b"natas34:pw").decode()
    assert seen["auth"] == "Basic " + expected

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    verdict = judge.validate("SOMETHINGELSE", "natas:last:34", "R-test")
    assert verdict.status == "rejected"


def test_the_last_level_judge_says_it_cannot_judge_without_a_credential():
    judge = NatasCredentialValidator()
    with pytest.raises(Exception) as excinfo:
        judge.validate("TOKEN", "natas:last:34", "R-test")
    assert "credential" in str(excinfo.value)


def test_the_last_level_declares_what_it_expects():
    info = NatasCredentialValidator().deliverable("natas:last:34")
    assert info["kind"] == "printed_by_target"
    assert info["min_length"] == 0


def test_the_configured_request_timeout_is_the_one_that_applies():
    """A profile keeps the timeout under `timeouts`; the request must use it."""
    from ctf_harness.llm.gateway import Gateway

    nested = Gateway.build({"model_id": "m", "backend": "mock",
                             "timeouts": {"request_s": 300, "retries": 2}}, mock=True)
    assert nested._configured_request_timeout() == 300
    flat = Gateway.build({"model_id": "m", "backend": "mock",
                          "request_s": 300, "retries": 2}, mock=True)
    assert flat._configured_request_timeout() == 300
