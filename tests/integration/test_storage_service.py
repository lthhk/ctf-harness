"""T01, T17-T20, T24: SQLite storage, legacy import and RunService (design doc §9, §11.4)."""
import json
import sqlite3
import threading
import time
from importlib import resources
from pathlib import Path

import pytest
from typer.testing import CliRunner

from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.events import EventLog
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.events import EventType
from ctf_harness.service import Conflict, NotFound, RunService, Unavailable
from ctf_harness.storage import MIGRATIONS
from ctf_harness.storage.database import Database
from ctf_harness.storage.legacy_import import LegacyImporter
from ctf_harness.storage.repository import RunLockedError, RunNotFoundError, SqliteRunStore

FLAG = "flag{202411041337}"
MOCK_SCRIPT = PROJECT_ROOT / "tests" / "fixtures" / "mock_rsa_sequence.jsonl"


@pytest.fixture
def service():
    svc = RunService(Settings.load(), recover=False)
    task = svc.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    yield svc, task
    svc.close()


class _SlowMock(MockLLMClient):
    """A mock backend that pauses on every request so control calls can interleave."""

    def generate(self, messages, tools, model_config):
        time.sleep(0.15)
        return super().generate(messages, tools, model_config)


def _slow_build(model_cfg, mock=False, mock_script=None, settings=None):
    return Gateway(_SlowMock(mock_script), {})


def _write_script(path: Path, actions: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(a) + "\n" for a in actions), encoding="utf-8")
    return path


# ---------------------------------------------------------------- T01
def test_mock_run_is_only_a_test_execution(service):
    svc, task = service
    snap, created = svc.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    assert created and snap["status"] == "QUEUED" and snap["execution_origin"] == "test"
    final = svc.wait(snap["run_id"], timeout=30)
    assert final["status"] == "SUCCEEDED" and final["verification_status"] == "VERIFIED"
    assert final["execution_origin"] == "test"
    # The formal repository has the task but no run from a mock execution.
    assert svc.store().count_runs() == 0
    assert svc.store("test").count_runs() == 1
    assert svc.list_runs()["total"] == 0
    # Mock artifacts live under var/test, never under the formal run directory.
    assert svc.settings.test_root.joinpath(snap["run_id"]).is_dir()
    assert not svc.settings.runs_root.joinpath(snap["run_id"]).exists()


def test_formal_repository_rejects_test_origin(service, tmp_path):
    svc, _ = service
    with pytest.raises(ValueError):
        svc.store().begin_run("R-x", None, {}, "c", "mock", "test")
    with pytest.raises(ValueError):
        svc.store("test").begin_run("R-y", None, {}, "c", "real", "real_model")


def test_real_run_without_credentials_is_unavailable(service, monkeypatch):
    svc, task = service
    for name in ("LLM_API_KEY", "LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(Unavailable) as exc:
        svc.create_run(task["task_id"])
    assert exc.value.status_code == 503 and svc.store().count_runs() == 0


# ---------------------------------------------------------------- T18
def test_cancel_without_writer_commits_once_and_repeats_conflict(service):
    svc, task = service
    # A run left SOLVING by a process that is gone (no live writer in this process).
    store = svc.store("test")
    run_id = "R-orphan"
    store.begin_run(run_id, None, {}, "rsa-basic", "mock", "test")
    store.append_event(run_id, EventType.run_started, {"model": "mock"})
    store.save_snapshot(run_id, status="SOLVING")
    store.release_writer(run_id)
    first = svc.cancel(run_id)
    assert first["status"] == "CANCELLED" and first["stop_code"] == "user_cancelled"
    kinds = [e["event_type"] for e in svc.events(run_id)["items"]]
    assert kinds == ["run.started", "run.cancelled"]
    with pytest.raises(Conflict):
        svc.cancel(run_id)
    assert [e["event_type"] for e in svc.events(run_id)["items"]] == kinds, "no second terminal state"


def test_cancel_live_run_then_repeats(service):
    svc, task = service
    snap, _ = svc.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    svc.wait(snap["run_id"], timeout=30)
    with pytest.raises(Conflict):
        svc.cancel(snap["run_id"])


# ---------------------------------------------------------------- T19
def _store(path: Path) -> SqliteRunStore:
    return SqliteRunStore(Database(path))


def test_transaction_snapshot_and_restart(tmp_path):
    db_path = tmp_path / "harness.sqlite3"
    store = _store(db_path)
    run_id = "R-restart"
    store.begin_run(run_id, None, {"effective_config": {"digest": "sha256:abc"}}, "rsa-basic",
                     "qwen", "real_model")
    log = EventLog(tmp_path / "events.jsonl", run_id, sink=store.ingest)
    for seq in range(3):
        log.append(EventType.model_responded, {"request_id": f"req-{seq}", "turn_id": f"T-{seq}",
                                               "input_tokens": 10, "output_tokens": 5, "usage_source": "reported"})
    log.append(EventType.tool_started, {"tool_call_id": "TC-001", "tool": "workspace.list"}, call_state="RUNNING")
    log.append(EventType.tool_completed, {"tool_call_id": "TC-001", "tool": "workspace.list", "status": "ok",
                                          "duration_ms": 3, "summary": "a b"}, call_state="COMPLETED")
    before = store.save_snapshot(run_id, status="SOLVING", verification_status="NOT_CHECKED")
    assert before["last_seq"] == 5 and before["revision"] == 5
    # A replayed event never writes its sequence number twice.
    store.ingest(log.read_all()[0])
    assert store.last_seq(run_id) == 5
    store.release_writer(run_id)
    store.close()

    reopened = _store(db_path)  # restart
    assert reopened.last_seq(run_id) == 5
    snap = reopened.snapshot(run_id)
    assert snap["status"] == "SOLVING" and snap["revision"] == 5
    assert reopened.db.integrity_check() == "ok"
    # Usage is accounted per request, not per event.
    usage = reopened.usage_summary(run_id)
    assert usage["requests"] == 3 and usage["reported"] == 3
    assert usage["input_tokens"] == 30 and usage["output_tokens"] == 15
    assert [c["status"] for c in reopened.tool_calls(run_id)] == ["ok"]
    assert reopened.chain_valid(run_id)
    reopened.append_event(run_id, EventType.run_finished, {"status": "EXHAUSTED"})
    assert reopened.last_seq(run_id) == 6
    assert reopened.chain_valid(run_id), "system events stay on the chain"
    reopened.close()


def test_second_writer_is_rejected(tmp_path):
    store = _store(tmp_path / "db.sqlite3")
    store.begin_run("R-lock", None, {}, "c", "m", "real_model")
    with pytest.raises(RunLockedError):
        store.begin_run("R-lock", None, {}, "c", "m", "real_model")
    store.release_writer("R-lock")
    with pytest.raises(RunNotFoundError):
        store.snapshot("R-missing")
    store.close()


# ---------------------------------------------------------------- T17
def test_stale_run_is_interrupted_and_diagnosable(tmp_path):
    db_path = tmp_path / "harness.sqlite3"
    run_id = "R-stale"
    store = _store(db_path)
    store.begin_run(run_id, None, {}, "c", "m", "real_model")
    log = EventLog(tmp_path / "e.jsonl", run_id, sink=store.ingest)
    log.append(EventType.run_started, {"model": "m"})
    log.append(EventType.tool_started, {"tool_call_id": "TC-001", "tool": "shell.run"}, call_state="RUNNING")
    store.save_snapshot(run_id, status="SOLVING")
    store.close()  # the process "dies" with a tool call in flight

    svc = RunService(Settings.load(), recover=False)
    try:
        # The service's own (empty) database has nothing to recover.
        assert svc.recover_stale_runs() == 0
        revived = SqliteRunStore(Database(db_path))  # a later process opening the same database
        try:
            assert revived.mark_interrupted(run_id) is True
            assert revived.mark_interrupted(run_id) is False, "terminal states are never rewritten"
            assert revived.get_run(run_id)["status"] == "INTERRUPTED"
            assert revived.get_run(run_id)["stop_code"] == "process_interrupted"
            assert [c["status"] for c in revived.incomplete_tool_calls(run_id)] == ["RUNNING"]
            assert revived.chain_valid(run_id)
            last = revived.events(run_id)[-1]
            assert last["event_type"] == "run.interrupted" and last["payload"]["source"] == "startup_recovery"
        finally:
            revived.close()
    finally:
        svc.close()


# ---------------------------------------------------------------- T20
def _legacy_root(tmp_path: Path) -> Path:
    root = tmp_path / "runs"
    real = [("R-1", True), ("R-2", True), ("R-3", False), ("R-4", False)]
    for run_id, complete in real:
        d = root / run_id
        (d / "attempts").mkdir(parents=True)
        (d / "run_manifest.json").write_text(json.dumps({
            "run_id": run_id, "challenge_id": "XBEN-005-24", "model_id": "Qwen/Qwen3-14B",
            "backend_name": "openai-compatible", "created_at": "2026-11-25T10:00:00+08:00"}))
        lines = [{"event_id": f"EVT-{i:04d}", "run_id": run_id, "seq": i, "event_type": "model.responded",
                  "data": {"request_id": f"{run_id}-req-{i}"}, "call_state": None,
                  "prev_hash": "0" * 64, "hash": "f" * 64, "timestamp": "2026-11-25T10:00:00+08:00"}
                 for i in range(1, 4)]
        if complete:
            lines.append({"event_id": "EVT-0004", "run_id": run_id, "seq": 4, "event_type": "run.finished",
                          "data": {"status": "EXHAUSTED"}, "call_state": None,
                          "prev_hash": "f" * 64, "hash": "e" * 64, "timestamp": "2026-11-25T10:00:00+08:00"})
            (d / "state.json").write_text(json.dumps({
                "run_id": run_id, "status": "EXHAUSTED", "flag_status": "accepted", "failure_reason": "max_steps_reached",
                "budget": {"tokens_used": 1234}, "updated_at": "2026-11-25T10:06:00+08:00"}))
        (d / "events.jsonl").write_text("".join(json.dumps(l) + "\n" for l in lines))
    for n in range(3):
        d = root / f"R-mock-{n}"
        d.mkdir()
        (d / "run_manifest.json").write_text(json.dumps({"run_id": d.name, "backend_name": "mock"}))
    return root


def test_legacy_import_counts_idempotent_and_never_upgrades(tmp_path):
    root = _legacy_root(tmp_path)
    store = _store(tmp_path / "harness.sqlite3")
    importer = LegacyImporter(root, store, tmp_path / "diag")
    summary = importer.run()
    assert summary["real_model"]["imported"] == 2 and summary["real_model"]["events"] == 8
    assert summary["real_model"]["missing_terminal"] == 2
    assert summary["test_excluded"] == 3
    assert store.count_runs() == 2, "mock and missing-terminal records stay out of the formal repository"
    assert sorted(p.name for p in (tmp_path / "diag").iterdir()) == ["R-3.json", "R-4.json"]

    # Legacy `accepted` is kept as a label and is never an independent verdict.
    run = store.get_run("R-1")
    assert run["status"] == "EXHAUSTED" and run["verification_status"] == "UNAVAILABLE"
    assert run["legacy_flag_status"] == "accepted" and run["source"] == "legacy"
    assert run["stop_code"] == "max_steps_reached"
    assert store.last_seq("R-1") == 4 and store.usage_summary("R-1")["requests"] == 3
    assert store.get_manifest("R-1")["model_id"] == "Qwen/Qwen3-14B"

    again = importer.run()
    assert again["real_model"]["imported"] == 0 and again["real_model"]["unchanged"] == 2
    assert store.count_runs() == 2 and store.last_seq("R-1") == 4

    # A changed record with the same run id is a conflict: the stored record and
    # its terminal state are kept, the difference is reported.
    (root / "R-1" / "state.json").write_text(json.dumps({"run_id": "R-1", "status": "FAILED", "flag_status": "candidate"}))
    changed = LegacyImporter(root, store, tmp_path / "diag").run()
    assert changed["real_model"]["imported"] == 0
    assert changed["real_model"]["conflicts"] == 1
    assert store.count_runs() == 2
    assert store.get_run("R-1")["status"] == "EXHAUSTED", "the stored record keeps its own facts"
    store.close()


def test_real_history_dry_run_matches_baseline(tmp_path):
    """The dry run over a corpus writes nothing and counts every record.

    The corpus is built by the test: the repository's own run records are
    prunable data, and a test must not depend on what the operator kept.
    """
    root = _legacy_root(tmp_path / "corpus")
    store = _store(Path(Settings.load().test_db_path).with_name("legacy-dry.sqlite3"))
    try:
        summary = LegacyImporter(root, store).run(dry_run=True)
        rows_after_dry_run = store.count_runs()
    finally:
        store.close()
    assert summary["real_model"] == {"imported": 2, "unchanged": 0, "events": 8,
                                     "missing_terminal": 2, "conflicts": 0}
    assert summary["test_excluded"] == 3 and summary["unconfirmed"] == 0
    assert rows_after_dry_run == 0, "dry run writes nothing"


def test_cli_reports_legacy_classification(tmp_path):
    from ctf_harness.cli import app

    root = _legacy_root(tmp_path / "corpus")
    result = CliRunner().invoke(app, ["import-legacy", "--runs-root", str(root), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "real_model to_import=2 unchanged=0 events=8" in result.output
    assert "missing_terminal=2" in result.output
    assert "test_excluded=3" in result.output
    assert "unconfirmed=0" in result.output


# ---------------------------------------------------------------- T24
def test_user_supplement_is_its_own_event_and_marks_assisted(service, monkeypatch):
    svc, task = service
    # The path changes on purpose: an identical action with an identical result is
    # now stopped as a stall, and this test is about the user supplement.
    script = _write_script(Path(Settings.load().test_root) / "slow.jsonl", [
        {"kind": "tool_call", "tool_name": "workspace.list",
         "arguments": {"path": f"probe-{i}"}} for i in range(40)
    ] + [{"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": FLAG}}])
    monkeypatch.setattr(Gateway, "build", staticmethod(_slow_build))
    # 41 turns do not fit the default budget: every request re-sends the tool
    # schemas and the static context, so a turn costs ~5.6k tokens before the
    # model says anything. The real-model profile is the one that fits.
    snap, _ = svc.create_run(task["task_id"], mock=True, mock_script=script,
                             budget_profile="real_model")
    run_id = snap["run_id"]
    store = svc.store("test")
    deadline = time.monotonic() + 20
    while store.last_seq(run_id) < 4 and time.monotonic() < deadline:
        time.sleep(0.02)
    accepted = svc.submit_message(run_id, "优先检查 attachments 里的 note")
    assert accepted == {"queued": True, "interaction": "assisted"}
    final = svc.wait(run_id, timeout=30)
    assert final["status"] == "SUCCEEDED" and final["interaction"] == "assisted"
    kinds = [e["event_type"] for e in svc.events(run_id)["items"]]
    assert kinds.count("user.message") == 1
    message = svc.run_detail(run_id, "messages")
    assert any(m["role"] == "user" and m["interaction"] == "assisted" for m in message)
    with pytest.raises(Conflict):
        svc.submit_message(run_id, "too late")


def test_a_setup_failure_does_not_leave_an_orphaned_run(service, monkeypatch):
    """A failure between the task registration and the loop must still be visible."""
    svc, task = service
    from ctf_harness.core import orchestrator as orch_module

    def boom(*args, **kwargs):
        raise RuntimeError("setup exploded")

    monkeypatch.setattr(orch_module.SandboxExecutor, "__init__", boom)
    snap, _ = svc.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    final = svc.wait(snap["run_id"], timeout=20)
    assert final["status"] == "FAILED"
    assert "setup exploded" in (final["reason"] or "")
    kinds = [e["event_type"] for e in svc.events(snap["run_id"])["items"]]
    assert "run.failed" in kinds
    # The run never stays in CREATED without a diagnostic.
    assert final["status"] != "CREATED"


def test_run_start_failure_is_recorded(service, monkeypatch):
    svc, task = service

    def boom(*args, **kwargs):
        raise RuntimeError("backend unreachable")

    monkeypatch.setattr(Gateway, "build", staticmethod(boom))
    snap, _ = svc.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    final = svc.wait(snap["run_id"], timeout=20)
    assert final["status"] == "FAILED" and "backend unreachable" in final["reason"]
    assert svc.events(snap["run_id"])["items"][0]["event_type"] == "run.failed"
    assert svc.diagnose(snap["run_id"])["chain_valid"]


# ---------------------------------------------------------------- export
def test_export_round_trip(service, tmp_path):
    svc, task = service
    snap, _ = svc.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    run_id = svc.wait(snap["run_id"], timeout=30)["run_id"]
    from ctf_harness.storage.export import export_run

    out = export_run(svc.store("test"), run_id, tmp_path / "export")
    log = EventLog(out / "events.jsonl", run_id)
    assert log.verify_chain()
    stored = svc.events(run_id, limit=500)["items"]
    assert len(log.read_all()) == len(stored)
    state = json.loads((out / "state.json").read_text(encoding="utf-8"))
    assert state["status"] == "SUCCEEDED" and state["exported_from"] == "sqlite"
    assert json.loads((out / "run_manifest.json").read_text(encoding="utf-8"))["run_id"] == run_id
    assert svc.report_path(run_id).exists()
    assert svc.rerun(run_id)[1] is True


def test_idempotent_create_and_unknown_run(service):
    svc, task = service
    first, created = svc.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT,
                                    request_id="req-1", start=False)
    again, created_again = svc.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT,
                                          request_id="req-1", start=False)
    assert created and not created_again and again["run_id"] == first["run_id"]
    with pytest.raises(NotFound):
        svc.snapshot("R-does-not-exist")
    with pytest.raises(NotFound):
        svc.create_run("T-unknown", mock=True, mock_script=MOCK_SCRIPT)
    assert not svc.is_active(first["run_id"]), "start=False never launches the loop"


# ---------------------------------------------------------------- migrations
def _old_database(path: Path, versions: tuple[str, ...]) -> None:
    """A database as an older release left it: the schema and the older markers."""
    conn = sqlite3.connect(path)
    try:
        # The harness always runs on a WAL database: the mode is not part of
        # the migration, and converting it would need a lock of its own.
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        for version in versions:
            sql = (resources.files("ctf_harness.storage") / "migrations" / version).read_text(encoding="utf-8")
            conn.executescript(sql)
            conn.execute("INSERT INTO schema_migrations VALUES (?, ?)",
                         (version, "2026-01-01T00:00:00+00:00"))
        conn.commit()
    finally:
        conn.close()


def _versions_before(version: str) -> tuple[str, ...]:
    """The migrations that came before one of them.

    A test about a migration needs a database from before that migration, not
    from before the newest one: the newest one changes every time.
    """
    return MIGRATIONS[:MIGRATIONS.index(version)]


def _markers(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
    finally:
        conn.close()


def _columns(path: Path, table: str) -> set[str]:
    conn = sqlite3.connect(path)
    try:
        return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    finally:
        conn.close()


def test_two_connections_open_the_same_old_database(tmp_path):
    """Two connections that open the same old file both succeed.

    A migration is applied in one transaction: its statements and its marker
    are committed together, so the second connection finds the migration
    applied instead of running the same ALTER TABLE a second time.
    """
    db_path = tmp_path / "harness.sqlite3"
    _old_database(db_path, MIGRATIONS[:-1])

    barrier = threading.Barrier(2)
    errors: list[Exception] = []

    def open_it() -> None:
        try:
            barrier.wait(timeout=30)
            Database(db_path).close()
        except Exception as exc:  # noqa: BLE001 - the failure is asserted below
            errors.append(exc)

    threads = [threading.Thread(target=open_it) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(thread.is_alive() for thread in threads), "the migration did not finish"
    assert not errors, f"a concurrent migration failed: {errors!r}"

    assert _markers(db_path) == sorted(MIGRATIONS), "every migration is applied exactly once"
    assert {"writer_boot_id", "writer_start_ticks"} <= _columns(db_path, "runs")


def test_a_migration_interrupted_before_its_marker_still_upgrades(tmp_path):
    """A column without its marker does not block the upgrade for ever.

    The statements of a migration and its marker are committed together, so
    this state cannot arise any more; a database that already carries it is
    upgraded anyway.
    """
    db_path = tmp_path / "harness.sqlite3"
    _old_database(db_path, _versions_before("0007_writer_identity.sql"))
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("ALTER TABLE runs ADD COLUMN writer_boot_id TEXT")
        conn.commit()
    finally:
        conn.close()

    Database(db_path).close()

    assert "0007_writer_identity.sql" in _markers(db_path)
    assert {"writer_boot_id", "writer_start_ticks"} <= _columns(db_path, "runs")



def test_an_incompatible_writer_column_does_not_mark_the_migration_applied(tmp_path):
    db_path = tmp_path / "harness.sqlite3"
    _old_database(db_path, _versions_before("0007_writer_identity.sql"))
    with sqlite3.connect(db_path) as conn:
        conn.execute("ALTER TABLE runs ADD COLUMN writer_boot_id INTEGER")
    with pytest.raises(sqlite3.OperationalError, match="duplicate column name"):
        Database(db_path)
    assert "0007_writer_identity.sql" not in _markers(db_path)
