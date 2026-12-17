"""A run that ended is either solved or it is not.

The state "it ended, nobody knows" is retired.  The records written before the
change are judged again under the rule that applies now, and the migration
that catches the ones nobody re-judges stops them - it never promotes them.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

from ctf_harness.models.run import RunStatus, StopCode, normalize_status
from ctf_harness.storage.database import Database, _apply, _statements
from ctf_harness.storage.repository import RunStore

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "normalize_legacy_runs.py"


def _script():
    """The maintenance script that re-judges the old records."""
    spec = importlib.util.spec_from_file_location("normalize_legacy_runs", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # The module has to be in sys.modules before it runs: a dataclass looks
    # its own module up there when it is created.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _store(tmp_path: Path) -> RunStore:
    db = Database(tmp_path / "harness.sqlite3")
    store = RunStore(db)
    store.ensure_workspace()
    task_id = store.register_task("c1", "C1", "digest", "web-basic", "local", "c1",
                                  "authorized_remote")
    store.begin_run("R-1", task_id, {"effective_config": {}}, "c1", "mock", store.origin)
    return store


def _run_dir(tmp_path: Path, candidate: str, body: bytes, digest: str) -> Path:
    run_dir = tmp_path / "runs" / "R-1"
    (run_dir / "attempts").mkdir(parents=True)
    (run_dir / "artifacts" / "sha256").mkdir(parents=True)
    (run_dir / "artifacts" / "sha256" / digest).write_bytes(body)
    (run_dir / "state.json").write_text(json.dumps({
        "run_id": "R-1", "status": "COMPLETED_UNVERIFIED", "candidate_flag": candidate,
        "flag_status": "format_valid", "verification_status": "FORMAT_VALID",
        "final_answer": None, "stop_code": None, "failure_reason": "",
        "budget": {"tokens_used": 10}, "candidates": [
            {"candidate_id": "C-001", "candidate_value": candidate,
             "candidate_hash": "sha256:" + "a" * 64, "origin": "model_proposed",
             "format_verdict": "valid", "independent_verdict": "unavailable"}],
        "updated_at": "2026-12-01T10:00:00+00:00"}))
    (run_dir / "attempts" / "A-001.json").write_text(json.dumps({
        "attempt_id": "A-001", "action": {"tool": "web.request", "arguments": {"url": "http://t/"}},
        "artifact_refs": ["artifact://sha256/" + digest], "outcome": "accepted",
        "observation_summary": "HTTP 200"}))
    return run_dir


def _artifact(store: RunStore, digest: str, kind: str = "network_exchange") -> None:
    with store.db.transaction() as conn:
        conn.execute(
            "INSERT INTO artifacts (run_id, artifact_id, uri, digest, kind, size_bytes, "
            "relative_key, created_at) VALUES (?,?,?,?,?,?,?,?)",
            ("R-1", digest[:16], "artifact://sha256/" + digest, digest, kind, 10,
             "artifacts/sha256/" + digest, "2026-12-01T10:00:00+00:00"))


def test_the_retired_state_becomes_a_stopped_run():
    assert normalize_status("COMPLETED_UNVERIFIED") == RunStatus.STOPPED.value
    assert normalize_status("SUCCEEDED") == "SUCCEEDED"
    assert normalize_status(None) == ""


def test_the_migration_stops_a_legacy_record_and_never_promotes_it(tmp_path):
    store = _store(tmp_path)
    with store.db.transaction() as conn:
        conn.execute("UPDATE runs SET status='COMPLETED_UNVERIFIED', verification_status='FORMAT_VALID', "
                     "reason='' WHERE run_id='R-1'")
    for statement in _statements("0008_retired_run_status.sql"):
        _apply(store.db.conn, "0008_retired_run_status.sql", statement)
    run = store.get_run("R-1")
    assert run["status"] == RunStatus.STOPPED.value
    assert run["stop_code"] == StopCode.CANDIDATE_REJECTED.value
    assert run["verification_status"] != "VERIFIED"


def test_a_value_the_target_returned_promotes_the_old_record(tmp_path):
    module = _script()
    store = _store(tmp_path)
    digest = "b" * 64
    _artifact(store, digest)
    run_dir = _run_dir(tmp_path, "FLAG{abc}", b"the flag is FLAG{abc} here", digest)
    judged = module._judge(store, "R-1", run_dir)
    assert judged is not None and judged.accepted
    assert judged.kind == "target_output"
    assert judged.evidence_ref == "artifact://sha256/" + digest


def test_a_value_the_target_never_returned_leaves_the_old_record_stopped(tmp_path):
    module = _script()
    store = _store(tmp_path)
    digest = "c" * 64
    _artifact(store, digest)
    run_dir = _run_dir(tmp_path, "FLAG{abc}", b"nothing to see here", digest)
    judged = module._judge(store, "R-1", run_dir)
    assert judged is not None and not judged.accepted


def test_an_independent_refusal_is_not_overruled(tmp_path):
    module = _script()
    store = _store(tmp_path)
    digest = "d" * 64
    _artifact(store, digest)
    with store.db.transaction() as conn:
        conn.execute(
            "INSERT INTO validations (run_id, validation_id, candidate_digest, kind, "
            "validator_version, verdict, created_at) VALUES (?,?,?,?,?,?,?)",
            ("R-1", "FV-001", "sha256:x", "independent", "v1", "REJECTED", "2026-12-01T10:00:00+00:00"))
    run_dir = _run_dir(tmp_path, "FLAG{abc}", b"the flag is FLAG{abc} here", digest)
    judged = module._judge(store, "R-1", run_dir)
    assert judged is not None and not judged.accepted
    assert judged.kind == "independent"
