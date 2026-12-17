"""Regression tests for the ninth audit round (hints, failures, sessions, candidates)."""
from __future__ import annotations

from pathlib import Path

from ctf_harness.core.observation_reducer import _uploaded_path_hint, reduce_web_observation
from ctf_harness.evaluation.metrics import classify_failure


# ---------- 1) the upload hint used to raise NameError and kill the run ----------

def test_the_upload_hint_survives_a_response_without_an_href():
    """`window` was undefined in the fallback branch: a NameError inside a hint."""
    text = "<html><body>The file upload/abc123.php</a> has been uploaded</body></html>"
    assert "upload/abc123.php" in _uploaded_path_hint(text)


def test_the_upload_hint_reads_a_name_behind_markup():
    text = "<html><body>The file <b>upload/abc123.php</b> has been uploaded</body></html>"
    assert "upload/abc123.php" in _uploaded_path_hint(text)


def test_the_upload_hint_says_nothing_without_a_name():
    assert _uploaded_path_hint("<html><body>has been uploaded</body></html>") == ""


def test_a_upload_observation_does_not_raise():
    body = b"<html><body>The file upload/abc123.php</a> has been uploaded</body></html>"
    reduced = reduce_web_observation("http://t/index.php", 200,
                                     {"Content-Type": "text/html"}, body,
                                     action_sig="web.upload:POST")
    assert "uploaded_path" in reduced or "upload" in reduced


# ---------- 2) our own bug is not an infrastructure failure ----------

def test_a_harness_bug_is_its_own_category():
    assert classify_failure("FAILED", "NOT_CHECKED", "harness_error") == "harness_error"
    assert classify_failure("FAILED", "NOT_CHECKED", "runtime_error") == "infrastructure_error"


# ---------- 4) a corrected candidate reaches SQLite ----------

def test_a_corrected_candidate_value_is_written_back(tmp_path):
    from ctf_harness.storage.database import Database
    from ctf_harness.storage.repository import SqliteRunStore

    store = SqliteRunStore(Database(tmp_path / "h.sqlite3"))
    try:
        store.begin_run("R-1", None, {}, "c", "m", "real_model")
        store.register_candidate("R-1", {"candidate_id": "C-001", "candidate_hash": "sha256:aaa",
                                         "candidate_value": "flag{typo}", "origin": "target_observed"})
        store.register_candidate("R-1", {"candidate_id": "C-001", "candidate_hash": "sha256:bbb",
                                         "candidate_value": "flag{correct}",
                                         "origin": "target_observed", "format_verdict": "valid"})
        row = store.candidates("R-1")[0]
        assert row["candidate_value"] == "flag{correct}"
        assert row["candidate_hash"] == "sha256:bbb"
    finally:
        store.close()
