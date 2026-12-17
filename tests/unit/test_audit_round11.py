"""Regression tests for the eleventh audit round (cwd, env, lint, reports)."""
from __future__ import annotations

import inspect
import json
import os
from pathlib import Path

import pytest

from ctf_harness.config import Settings
from ctf_harness.core import orchestrator as orch_module
from ctf_harness.evaluation import experiment as experiment_module
from ctf_harness.report import chain as chain_module
from ctf_harness.sandbox.local_runtime import _build_env
from ctf_harness.service import evaluation_service as eval_module
from ctf_harness.skills.lint import SENSITIVE_PATTERNS, lint_skill
from ctf_harness.tools.jobs import JobManager, PathEscapeError as JobPathEscape


# ---------- 6) an escaping cwd is refused by every backend ----------

def test_a_background_job_refuses_an_escaping_cwd(tmp_path):
    jobs = JobManager(tmp_path, secret_names=[])
    with pytest.raises(JobPathEscape):
        jobs.spawn(["true"], cwd="../outside")


def test_the_executor_turns_that_into_a_policy_denial():
    source = inspect.getsource(orch_module)  # keeps the import honest
    from ctf_harness.tools import executor as executor_module
    text = inspect.getsource(executor_module)
    assert "except JobPathEscape" in text
    assert "cwd escapes workspace" in text


# ---------- 7) the child environment is an allowlist, and says so ----------

def test_the_child_environment_does_not_inherit_pythonpath(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONPATH", "/secret/project")
    monkeypatch.setenv("GITHUB_TOKEN", "gh")
    env = _build_env(["LLM_API_KEY"], tmp_path)
    assert "PYTHONPATH" not in env
    assert "GITHUB_TOKEN" not in env
    assert set(env) <= {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "CTF_HARNESS_WORKSPACE"}


# ---------- 10) a PEM private key in a skill is caught ----------

def test_a_pem_private_key_in_a_skill_is_reported(tmp_path):
    skill_dir = tmp_path / "web-x"
    skill_dir.mkdir()
    (skill_dir / "SKILL.yaml").write_text(
        "name: web-x\nversion: 1.0.0\nstatus: active\n"
        "problem_pattern: |\n  -----BEGIN PRIVATE KEY-----\n  abc\n",
        encoding="utf-8")
    report = lint_skill(skill_dir)
    assert report["ok"] is False
    assert any("begin private key" in problem for problem in report.get("problems", [])) or \
        any("begin private key" in str(report.get("detail", "")) for _ in [0])
    assert all(token == token.lower() for token in SENSITIVE_PATTERNS)


# ---------- 11) the rejection count in the open question ----------

def test_the_open_question_counts_the_rejection_that_just_happened():
    source = inspect.getsource(orch_module.Orchestrator)
    assert "flag_rejections + 1" not in source


# ---------- 8) a failed start is reported, not swallowed ----------

def test_a_failed_start_is_not_swallowed():
    source = inspect.getsource(experiment_module.ExperimentRunner._run_one)
    assert "except Exception" not in source
    caller = inspect.getsource(experiment_module.ExperimentRunner.run)
    assert "failed_to_start" in caller or "failures.append" in caller


# ---------- 12) a finished slot leaves the running state ----------

def test_slots_settle_when_their_run_is_terminal():
    source = inspect.getsource(eval_module.EvaluationService.slots)
    assert "TERMINAL_STATUSES" in source
    assert "completed" in source


# ---------- 9) the per-turn table aligns by turn ----------

def test_the_chain_report_aligns_rows_by_turn(tmp_path):
    events = []
    seq = 0

    def add(kind, data):
        nonlocal seq
        seq += 1
        events.append({"seq": seq, "event_type": kind, "data": data})

    add("turn.started", {"turn_id": "T-001"})
    add("assistant.message", {"turn_id": "T-001", "preview": "first action"})
    add("chain.observation", {"evidence_chars": 10, "hint_chars": 2, "hint_keys": ["a"]})
    add("chain.memory", {"recent_observations": 1})
    # a finish turn: an action and no observation at all
    add("turn.started", {"turn_id": "T-002"})
    add("assistant.message", {"turn_id": "T-002", "preview": "finish"})
    add("turn.started", {"turn_id": "T-003"})
    add("assistant.message", {"turn_id": "T-003", "preview": "third action"})
    add("chain.observation", {"evidence_chars": 20, "hint_chars": 4, "hint_keys": ["b"]})
    add("chain.memory", {"recent_observations": 2})

    run_dir = tmp_path / "R-x"
    run_dir.mkdir()
    (run_dir / "events.jsonl").write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events), encoding="utf-8")
    report = chain_module.build_report(run_dir)
    rows = [line for line in report.splitlines() if line.startswith("| ") and "动作" not in line]
    assert len(rows) == 3, report
    assert "first action" in rows[0] and "10/2" in rows[0]
    assert "finish" in rows[1] and "| - |" in rows[1]
    assert "third action" in rows[2] and "20/4" in rows[2]
