"""Tool-layer defects found by the audit.

A schema that declares a field the implementation ignores, a path escape that
raises instead of refusing, a whole-file read to slice 200 lines out of it, and
a model-supplied regex that can hang the run are all ways a tool call ends the
run instead of answering it.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ctf_harness.core.orchestrator import _redact_sensitive
from ctf_harness.tools.artifact import ArtifactStore
from ctf_harness.tools.executor import SandboxExecutor
from ctf_harness.tools.session import PathEscapeError as SessionPathEscape
from ctf_harness.tools.session import SessionManager
from ctf_harness.tools.workspace import PatternError, Workspace


def _executor(tmp: Path) -> SandboxExecutor:
    return SandboxExecutor(Workspace(tmp), ArtifactStore(tmp / "artifacts", "R-test"),
                           None, None)  # type: ignore[arg-type]


# ---------- session.open ----------
def test_session_open_honours_its_declared_timeout(tmp_path: Path):
    manager = SessionManager("R-test", tmp_path)
    sid = manager.open(["python3", "-c", "import time;time.sleep(5)"], ".", timeout_seconds=3)
    assert manager._sessions[sid].max_lifetime_s == 3
    manager.close_all()


def test_a_session_cwd_outside_the_workspace_is_refused_not_raised(tmp_path: Path):
    manager = SessionManager("R-test", tmp_path)
    with pytest.raises(SessionPathEscape):
        manager.open(["python3", "-c", "pass"], "../../etc")


def test_the_executor_turns_that_into_a_policy_denial(tmp_path: Path):
    ex = _executor(tmp_path)
    ex.sessions = SessionManager("R-test", tmp_path)
    result = ex.execute("session.open", {"argv": ["python3", "-c", "pass"], "cwd": "../../etc"})
    assert result.result.status.value == "policy_denied"


# ---------- workspace bounds ----------
def test_reading_a_huge_file_does_not_read_it_whole(tmp_path: Path):
    from ctf_harness.tools.workspace import MAX_READ_BYTES

    ws = Workspace(tmp_path)
    big = tmp_path / "big.txt"
    big.write_text("x" * (MAX_READ_BYTES + 1024))
    body = ws.read("big.txt", 0, 3)
    assert "只读了前" in body


def test_a_malformed_regex_is_a_tool_error_not_a_traceback(tmp_path: Path):
    ex = _executor(tmp_path)
    result = ex.execute("workspace.search", {"pattern": "[unclosed", "regex": True})
    assert result.result.status.value == "invalid_arguments"
    assert "正则不合法" in result.result.summary


def test_an_overlong_regex_is_refused(tmp_path: Path):
    ws = Workspace(tmp_path)
    with pytest.raises(PatternError):
        ws.search("x" * 500, regex=True)


def test_a_search_path_outside_the_workspace_is_a_policy_denial(tmp_path: Path):
    ex = _executor(tmp_path)
    result = ex.execute("workspace.search", {"pattern": "x", "path": "../../etc"})
    assert result.result.status.value == "policy_denied"


# ---------- binary.info ----------
def test_binary_info_does_not_read_an_unbounded_file(tmp_path: Path):
    from ctf_harness.tools.executor import MAX_BINARY_BYTES

    assert MAX_BINARY_BYTES == 64 * 1024 * 1024
    ex = _executor(tmp_path)
    (tmp_path / "notelf.bin").write_bytes(b"not an elf")
    result = ex.execute("binary.info", {"path": "notelf.bin"})
    assert result.result.status.value == "ok"
    assert json.loads(result.result.summary)["format"] == "not-an-elf"


# ---------- argv credentials ----------
@pytest.mark.parametrize("argv,secret", [
    (["curl", "-u", "natas17:SECRETVALUE", "http://t/"], "SECRETVALUE"),
    (["sshpass", "-p", "SECRETVALUE", "ssh", "x"], "SECRETVALUE"),
    (["curl", "--password=SECRETVALUE", "http://t/"], "SECRETVALUE"),
])
def test_a_credential_in_argv_is_redacted(argv, secret):
    rendered = str(_redact_sensitive({"argv": argv}))
    assert secret not in rendered
    assert "<redacted>" in rendered


def test_an_ordinary_argv_is_not_touched():
    argv = ["python3", "blind.py", "--threads", "8"]
    assert _redact_sensitive({"argv": argv})["argv"] == argv


def test_a_port_number_after_a_flag_is_not_a_secret():
    argv = ["nc", "-l", "4444"]
    assert _redact_sensitive({"argv": argv})["argv"] == argv
