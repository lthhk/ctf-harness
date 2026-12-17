"""The tools the chain was missing, and the constraints that were not universal.

A model that cannot ask what the sandbox has, cannot run a job longer than one
turn, cannot keep a piece of evidence in front of itself and cannot read a
binary without parsing objdump output has to guess - and a guess costs a turn.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from ctf_harness.config import Settings
from ctf_harness.core.target_profile import TargetProfile
from ctf_harness.models.challenge import Capabilities
from ctf_harness.net_scope import subnet_of, target_allowed
from ctf_harness.tools.artifact import ArtifactStore
from ctf_harness.tools.executor import SandboxExecutor, _elf_info
from ctf_harness.tools.jobs import JobManager
from ctf_harness.tools.workspace import Workspace


def _job_id(summary: str) -> str:
    """The job summary is JSON on the first line, then a polling hint."""
    return json.loads(summary.splitlines()[0])["job_id"]


def _executor(tmp: Path) -> SandboxExecutor:
    return SandboxExecutor(Workspace(tmp), ArtifactStore(tmp / "artifacts", "R-test"),
                           None, None)  # type: ignore[arg-type]


# ---------- sandbox.probe ----------
def test_probe_reports_what_is_actually_installed(tmp_path: Path):
    result = _executor(tmp_path).execute("sandbox.probe", {})
    assert result.result.status.value == "ok"
    payload = json.loads(result.result.summary)
    assert payload["executables"]["python3"]
    assert payload["executables"]["nmap"] is None or payload["executables"]["nmap"]
    assert "requests" in payload["modules"]
    assert payload["python"]


# ---------- background jobs ----------
def test_a_background_job_returns_immediately_and_can_be_polled(tmp_path: Path):
    ex = _executor(tmp_path)
    started = ex.execute("sandbox.exec", {
        "argv": ["python3", "-c", "import time;print('hi',flush=True);time.sleep(0.4)"],
        "cwd": ".", "timeout_seconds": 30, "stdin_text": None, "background": True})
    job_id = _job_id(started.result.summary)
    status = json.loads(ex.execute("sandbox.job_status", {"job_id": job_id}).result.summary)
    assert status["job_id"] == job_id
    import time as _t
    _t.sleep(0.8)
    out = ex.execute("sandbox.job_output", {"job_id": job_id, "offset": 0, "limit": 100})
    assert "hi" in out.result.summary
    assert "next_offset=" in out.result.summary


def test_a_job_can_be_killed(tmp_path: Path):
    ex = _executor(tmp_path)
    started = ex.execute("sandbox.exec", {
        "argv": ["python3", "-c", "import time;time.sleep(30)"],
        "cwd": ".", "timeout_seconds": 30, "stdin_text": None, "background": True})
    job_id = _job_id(started.result.summary)
    killed = ex.execute("sandbox.job_kill", {"job_id": job_id})
    assert killed.result.summary == "killed"
    assert json.loads(ex.execute("sandbox.job_status", {"job_id": job_id}).result.summary)["state"] == "killed"


def test_a_background_job_tells_the_model_to_poll_it(tmp_path: Path):
    ex = _executor(tmp_path)
    started = ex.execute("sandbox.exec", {
        "argv": ["python3", "-c", "import time;time.sleep(5)"],
        "cwd": ".", "timeout_seconds": 30, "stdin_text": None, "background": True})
    assert "[job_hint]" in started.result.summary
    assert "sandbox.job_status" in started.result.summary
    assert "不会自动把结果交给你" in started.result.summary


def test_jobs_are_cleaned_up(tmp_path: Path):
    manager = JobManager(tmp_path)
    manager.spawn(["python3", "-c", "import time;time.sleep(30)"])
    manager.close_all()
    assert manager.snapshot()[0]["state"] in ("killed", "done", "failed")


# ---------- notes.pin ----------
def test_pin_requires_a_real_artifact_ref(tmp_path: Path):
    ex = _executor(tmp_path)
    ex.pin_callback = lambda **kw: None
    bad = ex.execute("notes.pin", {"artifact_ref": "../../etc/passwd", "note": "x"})
    assert bad.result.status.value == "invalid_arguments"
    good = ex.execute("notes.pin", {"artifact_ref": "artifact://sha256/" + "a" * 64,
                                    "note": "keep me", "line_range": [1, 5]})
    assert good.result.status.value == "ok"


# ---------- target.profile ----------
def test_target_profile_accumulates_from_observations():
    profile = TargetProfile()
    profile.note_response("http://t/login", "GET", 200,
                          b'<form method=post action=/login><input name=username></form>', "r1")
    profile.note_response("http://t/admin", "GET", 401, b"Unauthorized", "r2")
    profile.note_attempt("x' OR 1=1 -- -", "exit=200", "r3")
    rendered = profile.render(["口令在哪"])
    assert rendered["forms"][0]["fields"] == ["username"]
    assert rendered["endpoints"][-1]["status"] == 401
    assert rendered["auth"]["method"] == "basic-or-form"
    assert rendered["tried"][0]["payload"].startswith("x' OR")
    assert rendered["open_questions"] == ["口令在哪"]


# ---------- binary.info ----------
def test_binary_info_reads_an_elf(tmp_path: Path):
    import subprocess
    src = tmp_path / "t.c"
    src.write_text('#include <stdio.h>\nint main(){char b[64];gets(b);return 0;}\n')
    binary = tmp_path / "t"
    built = subprocess.run(["gcc", "-o", str(binary), str(src)], capture_output=True)
    if built.returncode:
        pytest.skip("no gcc")
    info = _elf_info(binary)
    assert info["format"] == "ELF"
    assert info["arch"] == "x86-64"
    assert info["bits"] == 64
    assert any(s["name"] == ".text" for s in info["sections"])
    assert info["nx"] in (True, False)
    assert "gets" in info["imports_sample"]


def test_binary_info_on_a_non_elf(tmp_path: Path):
    path = tmp_path / "notes.txt"
    path.write_text("just text, definitely not an ELF binary at all")
    assert _elf_info(path)["format"] == "not-an-elf"


def test_binary_info_rejects_a_path_outside_the_workspace(tmp_path: Path):
    ex = _executor(tmp_path)
    result = ex.execute("binary.info", {"path": "../../../etc/passwd"})
    assert result.result.status.value == "invalid_arguments"


# ---------- CIDR scope ----------
def test_a_cidr_target_authorises_the_block():
    assert target_allowed("http://203.0.113.77:8080/", ["203.0.113.0/24"]) is True
    assert target_allowed("http://203.0.114.1/", ["203.0.113.0/24"]) is False
    assert target_allowed("http://natas17.natas.labs.overthewire.org/", ["203.0.113.0/24"]) is False


def test_a_named_host_still_matches_exactly():
    assert target_allowed("http://natas17.natas.labs.overthewire.org/",
                          ["natas17.natas.labs.overthewire.org"]) is True
    assert target_allowed("http://evil.com/", ["natas17.natas.labs.overthewire.org"]) is False


def test_a_non_http_scheme_is_never_allowed():
    assert target_allowed("file:///etc/passwd", ["203.0.113.0/24"]) is False


def test_the_entry_subnet_is_derived():
    assert subnet_of("http://203.0.113.249:32982") == "203.0.113.0/24"
    assert subnet_of("http://natas17.natas.labs.overthewire.org/") == ""


# ---------- range budget ----------
def test_the_range_profile_exists_and_is_larger():
    settings = Settings.load()
    rng = settings.budget_profile("range")
    real = settings.budget_profile("real_model")
    assert rng["max_steps"] > real["max_steps"]
    assert rng["max_tool_calls"] > real["max_tool_calls"]
    assert rng["max_tokens"] > real["max_tokens"]


# ---------- capabilities ----------
def test_capabilities_default_to_nothing():
    caps = Capabilities()
    assert caps.blind_extraction is False
    assert caps.timing_oracle is False
    assert caps.secret_len is None
