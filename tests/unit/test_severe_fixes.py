"""The four defects that made a run read the wrong file, corrupt another run,
become unreadable after a crash, or never end.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from ctf_harness.core.budget import Budget
from ctf_harness.core.events import EventLog
from ctf_harness.models.events import EventType
from ctf_harness.models.run import BudgetState, RunState
from ctf_harness.tools.artifact import ArtifactStore


# ---------- F1: artifact traversal ----------
def test_an_artifact_ref_cannot_escape_the_run_directory(tmp_path: Path):
    store = ArtifactStore(tmp_path, "R-test")
    assert store.get("artifact://sha256/../../../../../../etc/hostname") is None
    assert store.read_range("artifact://sha256/../../../../../../etc/hostname") == ""
    assert store.get("artifact://sha256/not-a-digest") is None


def test_a_real_digest_still_reads(tmp_path: Path):
    store = ArtifactStore(tmp_path, "R-test")
    uri, _ = store.put(b"hello", "tool_output")
    assert store.get(uri) == b"hello"


# ---------- F3: truncated tail + gaps ----------
def _log(tmp_path: Path) -> EventLog:
    return EventLog(tmp_path / "events.jsonl", "R-test")


def test_a_half_written_last_line_does_not_break_the_log(tmp_path: Path):
    log = _log(tmp_path)
    log.append(EventType.run_created, {})
    log.append(EventType.run_started, {})
    with (tmp_path / "events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write('{"seq": 3, "event_id": "EVT-0003", "run_')
    reopened = _log(tmp_path)
    assert reopened.truncated_tail is True
    assert [e.seq for e in reopened.read_all()] == [1, 2]
    # A new event continues after the last good one.
    reopened.append(EventType.run_finished, {})
    assert [e.seq for e in _log(tmp_path).read_all()] == [1, 2, 3]


def test_a_broken_line_in_the_middle_is_still_corruption(tmp_path: Path):
    log = _log(tmp_path)
    log.append(EventType.run_created, {})
    log.append(EventType.run_started, {})
    path = tmp_path / "events.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    lines.insert(1, "{not json")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        _log(tmp_path)


def test_a_gap_in_the_export_is_detected(tmp_path: Path):
    log = _log(tmp_path)
    for _ in range(3):
        log.append(EventType.run_created, {})
    assert log.verify_export() is True
    path = tmp_path / "events.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join([lines[0], lines[2]]) + "\n", encoding="utf-8")
    assert _log(tmp_path).verify_export() is False


# ---------- F4: external wait cap ----------
def _budget(wall_limit: int) -> Budget:
    state = RunState(run_id="R-test", budget=BudgetState(wall_time_limit_seconds=wall_limit))
    return Budget.from_profile(state, {"max_tokens": 1000}, wall_limit=wall_limit)


def test_external_wait_is_capped_at_the_wall_limit():
    budget = _budget(wall_limit=10)
    budget.note_external_wait(10_000.0)
    assert budget.external_wait_seconds == 10.0
    assert budget.external_wait_capped is True
    # The run still ends on its own work once the cap is reached.
    time.sleep(0.05)
    assert budget.elapsed_seconds() < 10.0


def test_external_wait_below_the_cap_still_excludes_time():
    budget = _budget(wall_limit=1000)
    budget.note_external_wait(100.0)
    assert budget.external_wait_capped is False
    time.sleep(0.05)
    assert budget.elapsed_seconds() < 1.0


# ---------- F2: writer ownership ----------
def test_a_foreign_writer_blocks_snapshot_and_event(tmp_path: Path):
    from ctf_harness.models.events import EventType as ET
    from ctf_harness.storage.database import Database
    from ctf_harness.storage.repository import RunLockedError, RunStore

    db = Database(tmp_path / "runs.sqlite3")
    owner = RunStore(db)
    other = RunStore(db)
    owner.ensure_workspace()
    task_id = owner.register_task("c1", "C1", "digest", "web-basic", "local", "c1",
                                 "authorized_remote")
    owner.begin_run("R-1", task_id, {"effective_config": {}}, "c1", "mock", owner.origin)
    owner.save_snapshot("R-1", status="SOLVING")

    with pytest.raises(RunLockedError):
        other.save_snapshot("R-1", status="FAILED")
    with pytest.raises(RunLockedError):
        other.append_event("R-1", ET.run_failed, {"error": "x"})

    # The owner is unaffected and the run keeps its own status.
    assert owner.get_run("R-1")["status"] == "SOLVING"
    owner.save_snapshot("R-1", status="SUCCEEDED")
    # A terminal run stays writable for re-validation.
    other.save_snapshot("R-1", interaction="assisted")


def test_an_empty_reply_does_not_shrink_the_context():
    """Shrinking on an empty reply is what collapses the history.

    An empty reply is a provider fault, not an over-long prompt. Compacting on
    it strips the history and leaves the model with a state block and nothing
    to reason about, which is the shape that keeps answering empty.
    """
    import inspect

    from ctf_harness.core import orchestrator as module

    source = inspect.getsource(module.Orchestrator.solve)
    assert "empty_response_retry" in source
    assert "empty_response_shrink" not in source
    assert "ctx.input_budget = max(1, int(ctx.input_budget * 0.75))" not in source
