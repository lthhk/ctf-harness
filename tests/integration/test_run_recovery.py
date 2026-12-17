"""Cross process recovery: a run whose writer is still alive is never interrupted.

The recovery decision is taken from the writer recorded on the run, so a run
that another process is still executing survives a startup recovery.
"""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import ctf_harness
from ctf_harness.models.events import EventType
from ctf_harness.storage import repository
from ctf_harness.storage.database import Database
from ctf_harness.storage.repository import SqliteRunStore

SRC_ROOT = str(Path(ctf_harness.__file__).resolve().parent.parent)

# A harmless child process: it takes the writer of a run and waits for the
# parent to let it go. It never touches a target, a network or a credential.
CHILD = """
import sys
from ctf_harness.models.events import EventType
from ctf_harness.storage.database import Database
from ctf_harness.storage.repository import SqliteRunStore

db_path, run_id = sys.argv[1], sys.argv[2]
store = SqliteRunStore(Database(db_path))
store.begin_run(run_id, None, {}, "rsa-basic", "mock", "real_model")
store.append_event(run_id, EventType.run_started, {"model": "mock"})
store.save_snapshot(run_id, status="SOLVING")
print("ready", flush=True)
sys.stdin.readline()
store.close()
"""


def _start_writer(db_path: Path, run_id: str) -> subprocess.Popen:
    """Start a real second process that owns the writer of the run."""
    env = dict(os.environ)
    env["PYTHONPATH"] = SRC_ROOT + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(db_path), run_id],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, env=env, cwd=SRC_ROOT)
    ready = proc.stdout.readline().strip()
    assert ready == "ready", f"the child writer did not start: {ready!r} {proc.stderr.read()!r}"
    return proc


def _stop_writer(proc: subprocess.Popen) -> None:
    try:
        proc.stdin.write("\n")
        proc.stdin.flush()
        proc.wait(timeout=30)
    except Exception:  # noqa: BLE001 - the child is disposable
        proc.kill()
        proc.wait(timeout=30)


def _interrupted(store: SqliteRunStore, run_id: str) -> list[dict]:
    return [e for e in store.events(run_id) if e["event_type"] == EventType.run_interrupted.value]


def test_live_writer_in_another_process_is_never_interrupted(tmp_path):
    db_path = tmp_path / "harness.sqlite3"
    run_id = "R-live"
    proc = _start_writer(db_path, run_id)
    try:
        store = SqliteRunStore(Database(db_path))
        try:
            run = store.get_run(run_id)
            assert run["status"] == "SOLVING"
            assert run["writer_pid"] == proc.pid, "the run belongs to the other process"
            # The writer is alive: the run must survive the recovery untouched.
            assert store.mark_interrupted(run_id) is False
            assert store.get_run(run_id)["status"] == "SOLVING"
            assert _interrupted(store, run_id) == []
        finally:
            store.close()
    finally:
        _stop_writer(proc)

    # The writer is gone now: the run is interrupted, once.
    store = SqliteRunStore(Database(db_path))
    try:
        assert store.mark_interrupted(run_id) is True
        run = store.get_run(run_id)
        assert run["status"] == "INTERRUPTED"
        assert run["stop_code"] == "process_interrupted"
        assert run["ended_at"], "an interrupted run has an end"
        events = _interrupted(store, run_id)
        assert len(events) == 1
        assert events[0]["payload"]["source"] == "startup_recovery"
        assert store.chain_valid(run_id)
    finally:
        store.close()


def test_second_concurrent_recovery_writes_only_one_event(tmp_path):
    db_path = tmp_path / "harness.sqlite3"
    run_id = "R-race"
    store = SqliteRunStore(Database(db_path))
    store.begin_run(run_id, None, {}, "rsa-basic", "mock", "real_model")
    store.save_snapshot(run_id, status="SOLVING")
    store.release_writer(run_id)
    store.close()

    barrier = threading.Barrier(2)
    results: list[bool] = []
    errors: list[BaseException] = []

    def recover() -> None:
        other = SqliteRunStore(Database(db_path))
        try:
            barrier.wait(timeout=30)
            results.append(other.mark_interrupted(run_id))
        except BaseException as exc:  # noqa: BLE001 - a lost race must be reported
            errors.append(exc)
        finally:
            other.close()

    threads = [threading.Thread(target=recover) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(thread.is_alive() for thread in threads), "the recovery did not finish"
    assert not errors, f"a concurrent recovery raised: {errors!r}"
    assert results.count(True) == 1, f"only one recovery may win: {results}"

    store = SqliteRunStore(Database(db_path))
    try:
        assert len(_interrupted(store, run_id)) == 1
        assert store.get_run(run_id)["status"] == "INTERRUPTED"
        assert store.chain_valid(run_id)
    finally:
        store.close()


def test_snapshot_write_failure_rolls_back_and_the_retry_succeeds(tmp_path):
    db_path = tmp_path / "harness.sqlite3"
    run_id = "R-rollback"
    store = SqliteRunStore(Database(db_path))
    store.begin_run(run_id, None, {}, "rsa-basic", "mock", "real_model")
    store.save_snapshot(run_id, status="SOLVING")
    store.release_writer(run_id)
    store.db.conn.execute(
        "CREATE TRIGGER fail_interrupt BEFORE UPDATE ON runs WHEN NEW.status='INTERRUPTED' "
        "BEGIN SELECT RAISE(ABORT, 'snapshot write failed'); END;")
    with pytest.raises(sqlite3.Error):
        store.mark_interrupted(run_id)
    # The failed write left nothing behind: no event, no terminal status.
    assert store.get_run(run_id)["status"] == "SOLVING"
    assert _interrupted(store, run_id) == []
    store.db.conn.execute("DROP TRIGGER fail_interrupt")

    assert store.mark_interrupted(run_id) is True
    assert len(_interrupted(store, run_id)) == 1, "the retry writes the event once"
    assert store.get_run(run_id)["status"] == "INTERRUPTED"
    assert store.chain_valid(run_id)
    store.close()


def _orphan(store: SqliteRunStore, run_id: str, **writer: object) -> None:
    """A run left behind by another process, with a written down writer."""
    store.begin_run(run_id, None, {}, "rsa-basic", "mock", "real_model")
    store.save_snapshot(run_id, status="SOLVING")
    store.release_writer(run_id)
    columns = ", ".join(f"{name}=?" for name in writer)
    store.db.conn.execute(f"UPDATE runs SET {columns} WHERE run_id=?",
                          (*writer.values(), run_id))


def test_an_older_row_keeps_a_run_whose_pid_is_alive(tmp_path):
    """A row without the process identity falls back to the pid alone."""
    store = SqliteRunStore(Database(tmp_path / "harness.sqlite3"))
    _orphan(store, "R-legacy", writer_pid=os.getppid(), writer_boot_id=None,
            writer_start_ticks=None)
    assert store.mark_interrupted("R-legacy") is False
    assert store.get_run("R-legacy")["status"] == "SOLVING"
    store.close()


def test_a_writer_of_another_boot_is_interrupted(tmp_path):
    """The machine rebooted: the writer cannot be alive any more."""
    store = SqliteRunStore(Database(tmp_path / "harness.sqlite3"))
    _orphan(store, "R-boot", writer_pid=os.getppid(), writer_boot_id="0000-another-boot",
            writer_start_ticks=1)
    assert store.mark_interrupted("R-boot") is True
    assert store.get_run("R-boot")["status"] == "INTERRUPTED"
    assert len(_interrupted(store, "R-boot")) == 1
    store.close()


def test_a_reused_pid_is_interrupted(tmp_path):
    """The pid belongs to another process: the writer is gone."""
    store = SqliteRunStore(Database(tmp_path / "harness.sqlite3"))
    _orphan(store, "R-reused", writer_pid=os.getppid(),
            writer_boot_id=repository._boot_id(), writer_start_ticks=1)
    assert store.mark_interrupted("R-reused") is True
    assert store.get_run("R-reused")["status"] == "INTERRUPTED"
    store.close()


def test_an_unknown_writer_keeps_the_run(tmp_path, monkeypatch):
    """A question that cannot be answered never interrupts a run."""
    store = SqliteRunStore(Database(tmp_path / "harness.sqlite3"))
    _orphan(store, "R-unknown", writer_pid=os.getppid(), writer_boot_id=None,
            writer_start_ticks=None)
    monkeypatch.setattr(repository, "_pid_alive", lambda pid: None)
    assert store.mark_interrupted("R-unknown") is False
    assert store.get_run("R-unknown")["status"] == "SOLVING"
    assert _interrupted(store, "R-unknown") == []
    store.close()


def test_an_unreadable_start_time_keeps_a_live_writer(tmp_path, monkeypatch):
    """The start time cannot be read: the pid alone has the last word.

    `_proc_start_ticks` answers None when the process is not ours to read or
    when its line cannot be parsed. That is not a proof that the writer is
    gone: only a start time that is clearly a different one says that.
    """
    db_path = tmp_path / "harness.sqlite3"
    run_id = "R-unreadable"
    proc = _start_writer(db_path, run_id)
    try:
        store = SqliteRunStore(Database(db_path))
        try:
            run = store.get_run(run_id)
            assert run["writer_start_ticks"] is not None, "the writer wrote down its identity"
            # The start time of the writer cannot be read.
            monkeypatch.setattr(repository, "_proc_start_ticks", lambda pid: None)
            assert store.mark_interrupted(run_id) is False
            assert store.get_run(run_id)["status"] == "SOLVING"
            assert _interrupted(store, run_id) == []
        finally:
            store.close()
    finally:
        _stop_writer(proc)

    # The writer is gone now: the pid alone decides, and the run is interrupted.
    store = SqliteRunStore(Database(db_path))
    try:
        assert store.mark_interrupted(run_id) is True
        assert store.get_run(run_id)["status"] == "INTERRUPTED"
        assert len(_interrupted(store, run_id)) == 1
    finally:
        store.close()


def test_an_unreadable_recorded_start_time_falls_back_to_the_pid(tmp_path):
    """A recorded start time that cannot be read is not a difference.

    The pid has the last word when the two start times cannot be compared.
    """
    store = SqliteRunStore(Database(tmp_path / "harness.sqlite3"))
    _orphan(store, "R-broken", writer_pid=os.getppid(),
            writer_boot_id=repository._boot_id(), writer_start_ticks="not-a-number")
    assert store.mark_interrupted("R-broken") is False
    assert store.get_run("R-broken")["status"] == "SOLVING"
    assert _interrupted(store, "R-broken") == []
    store.close()
