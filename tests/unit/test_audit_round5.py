"""Regression tests for the fifth audit round (tools, jobs, admission, submit)."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

import pytest

from ctf_harness.config import Settings
from ctf_harness.core import orchestrator as orch_module
from ctf_harness.evaluation.metrics import classify_failure
from ctf_harness.tools.jobs import JobManager


# ---------- background jobs: same isolation as the sync path, and a real lifetime ----------

def test_a_background_job_does_not_inherit_the_harness_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "super-secret")
    monkeypatch.setenv("CTFD_TOKEN", "also-secret")
    jobs = JobManager(tmp_path, secret_names=["LLM_API_KEY", "CTFD_TOKEN"])
    job = jobs.spawn(["python3", "-c", "import os,json;print(json.dumps(dict(os.environ)))"])
    data = b""
    for _ in range(50):  # the child needs a moment to write
        data, _ = jobs.read_output(job.job_id)
        if data:
            break
        time.sleep(0.05)
    env = __import__("json").loads(data.decode().strip().splitlines()[-1])
    assert "LLM_API_KEY" not in env and "CTFD_TOKEN" not in env
    assert env.get("CTF_HARNESS_WORKSPACE") == str(tmp_path.resolve())


def test_an_expired_job_is_killed_when_it_is_next_touched(tmp_path):
    jobs = JobManager(tmp_path, secret_names=[])
    job = jobs.spawn(["sleep", "30"], max_lifetime_s=1)
    assert job.state() == "running"
    time.sleep(1.3)
    # `state()` only labels it; the access path is what enforces the lifetime.
    assert job.state() == "expired"
    jobs.get(job.job_id)
    time.sleep(0.3)
    assert job.killed and job.proc.poll() is not None


# ---------- admission: every reason the controller can return ends the run as a stop ----------

def test_every_admission_reason_maps_to_a_stop_code():
    source = (Path(orch_module.__file__).parent / "admission.py").read_text(encoding="utf-8")
    reasons = set(re.findall(r'AdmissionDecision\(False,[^)]*"([a-z_]+)"', source))
    reasons |= set(re.findall(r'AdmissionDecision\(False, 0, estimated_input, "([a-z_]+)"\)', source))
    mapped = set(orch_module._ADMISSION_STOP_CODES)
    assert reasons, "no admission reasons found - the regex needs updating"
    assert reasons <= mapped, f"unmapped admission reasons: {sorted(reasons - mapped)}"


def test_a_context_window_refusal_is_counted_apart():
    assert classify_failure("EXHAUSTED", "NOT_CHECKED", "context_window_exceeded") == \
        "context_window_exceeded"


# ---------- the injected skill body comes from the run's own snapshot ----------

class _Loader:
    def __init__(self):
        self.calls = []

    def read(self, name, run_id=None):
        self.calls.append((name, run_id))
        return {"body": f"body of {name}", "version": "9.9"}


class _Router:
    def __init__(self, loader):
        self.loader = loader


def test_the_injected_skill_body_is_read_from_the_frozen_snapshot():
    from ctf_harness.core.context_manager import ContextManager
    from ctf_harness.core.events import EventLog
    from ctf_harness.models.run import RunState

    loader = _Loader()
    orch = orch_module.Orchestrator.__new__(orch_module.Orchestrator)
    orch.skill_router = _Router(loader)
    state = RunState(run_id="R-freeze")
    ctx = ContextManager(input_budget=8000)
    ctx.start(state, {"title": "t", "description": "d", "categories": [], "network_profile": "offline"})
    events = EventLog(Path("/tmp/audit5-events.jsonl"), "R-freeze")
    skill = type("S", (), {"name": "web-recon"})()
    orch._inject_skill_rules(ctx, state, events, [skill], scored=[(5, skill)])
    assert loader.calls, "no skill body was read"
    assert all(run_id == "R-freeze" for _, run_id in loader.calls), loader.calls


# ---------- the validation cache key describes the value that is judged ----------

def test_the_validation_cache_key_is_built_after_the_transcription_fix():
    source = orch_module.Orchestrator._submit.__doc__ and None  # placeholder to keep flake quiet
    import inspect
    src = inspect.getsource(orch_module.Orchestrator._submit)
    key_at = src.find("key = (candidate_hash")
    fix_at = src.find("抄写修正")
    assert key_at > 0 and fix_at > 0
    assert key_at > fix_at, "the cache key must be built after the correction"


def test_a_malformed_delivery_is_explained_instead_of_silent():
    import inspect
    src = inspect.getsource(orch_module.Orchestrator.solve)
    i = src.find("if self._delivered_malformed(env, candidate):")
    assert i > 0
    branch = src[i:i + 1200]
    assert "add_feedback" in branch, "the model must be told why the delivery was refused"
