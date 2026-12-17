"""A timing oracle without an injected delay can never answer.

When the target's own source has no sleep(), the response time is identical
for a true and a false condition, so a script that measures time but never
injects SLEEP() converges on a wrong character and prints an empty password.
The exec diagnostic has to see the script to say so.
"""
from __future__ import annotations

import types
from pathlib import Path

from ctf_harness.tools.artifact import ArtifactStore
from ctf_harness.tools.executor import SandboxExecutor
from ctf_harness.tools.workspace import Workspace

TIMING_NO_SLEEP = """
import time, urllib.request
def probe(cond):
    start = time.time()
    urllib.request.urlopen(urllib.request.Request(URL, data=...), timeout=30).read()
    return (time.time() - start) > 4.0
print("PASSWORD:", "".join(chr(32) for _ in range(32)))
"""

TIMING_WITH_SLEEP = """
import time, urllib.request
def probe(cond):
    payload = '" OR (SELECT SLEEP(2) FROM users WHERE username=\\'x\\' AND %s) -- -' % cond
    start = time.time()
    urllib.request.urlopen(urllib.request.Request(URL, data=...), timeout=30).read()
    return (time.time() - start) > 2.0
print("PASSWORD:", "abc")
"""

BOOLEAN_ORACLE = """
import urllib.request
TRUE_WORD = "This user exists"
def ok(cond):
    return TRUE_WORD in urllib.request.urlopen(URL, timeout=15).read().decode()
print("PASSWORD:", "")
"""


class _Outcome:
    def __init__(self, stdout: bytes):
        self.stdout = stdout
        self.stderr = b""
        self.error = ""
        self.exit_code = 0
        self.status = "ok"
        self.duration_ms = 1


class _Sandbox:
    def __init__(self, stdout: bytes):
        self._stdout = stdout

    def execute(self, argv, cwd=".", timeout=30, stdin=None):
        return _Outcome(self._stdout)


def _exec(script: str, stdout: bytes, tmp: Path) -> str:
    workspace = Workspace(tmp)
    workspace.write("blind.py", script)
    executor = SandboxExecutor(workspace, ArtifactStore(tmp / "artifacts", "R-test"),
                               _Sandbox(stdout), None)  # type: ignore[arg-type]
    result = executor.execute("sandbox.exec", {"argv": ["python3", "blind.py"], "cwd": "."})
    return result.result.summary


def test_a_timing_oracle_without_sleep_is_called_out(tmp_path: Path):
    summary = _exec(TIMING_NO_SLEEP, b"PASSWORD: \n", tmp_path)
    assert "SLEEP" in summary and "耗时" in summary


def test_a_timing_oracle_with_sleep_is_not_nagged(tmp_path: Path):
    summary = _exec(TIMING_WITH_SLEEP, b"PASSWORD: abc\n", tmp_path)
    assert "没有任何 `SLEEP" not in summary


def test_a_boolean_oracle_on_a_silent_page_is_called_out(tmp_path: Path):
    summary = _exec(BOOLEAN_ORACLE, b"PASSWORD: \n", tmp_path)
    assert "布尔判据" in summary and "时间型盲注" in summary


def test_a_plain_script_gets_no_sqli_hint(tmp_path: Path):
    summary = _exec("print('hello')\n", b"hello\n", tmp_path)
    assert "SLEEP" not in summary and "布尔判据" not in summary


PARALLEL_TIMING = """
import time, urllib.request
from concurrent.futures import ThreadPoolExecutor
def probe(cond):
    payload = '" OR (SELECT SLEEP(2) FROM users WHERE %s) -- -' % cond
    start = time.time()
    urllib.request.urlopen(urllib.request.Request(URL, data=...), timeout=60).read()
    return (time.time() - start) > 2.0
with ThreadPoolExecutor(max_workers=8) as pool:
    print("PASSWORD:", "".join(pool.map(char_at, range(1, 33))))
"""

GARBAGE_PASSWORD = """
import time, urllib.request
def probe(cond):
    payload = '" OR (SELECT SLEEP(2) FROM users WHERE %s) -- -' % cond
    start = time.time()
    urllib.request.urlopen(urllib.request.Request(URL, data=...), timeout=60).read()
    return (time.time() - start) > 2.0
print("PASSWORD:", "fDGn2[n}sc9BUp3hZzPRN\\\\pg5SZt40op")
"""


def test_a_parallel_timing_script_is_told_to_run_sequentially(tmp_path: Path):
    summary = _exec(PARALLEL_TIMING, b"PASSWORD: fDGn2A6G\n", tmp_path)
    assert "单线程" in summary and "ThreadPoolExecutor" in summary


def test_a_garbage_password_from_a_timing_script_is_called_out(tmp_path: Path):
    summary = _exec(GARBAGE_PASSWORD, b"PASSWORD: fDGn2[n}sc9BUp3hZzPRN\\pg5SZt40op\n", tmp_path)
    assert "非字母数字字符" in summary


def test_a_clean_password_is_not_nagged(tmp_path: Path):
    summary = _exec(GARBAGE_PASSWORD.replace("fDGn2[n}sc9BUp3hZzPRN\\\\pg5SZt40op", "fDGn2A6Gsc9BUp3hZzPRNpg5SZt40op"),
                    b"PASSWORD: fDGn2A6Gsc9BUp3hZzPRNpg5SZt40op\n", tmp_path)
    assert "非字母数字字符" not in summary
