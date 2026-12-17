"""Only the files an action touches belong to its environment state.

The whole workspace listing used to be part of the digest, so writing any file
anywhere reset the stall counter: a model that re-ran the same failing command
after each edit looked like it was making progress, and one run repeated the
same `KeyError` eleven times without the stall rule ever firing.
"""
from __future__ import annotations

from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.models.tool import ToolCall


class _Cookie:
    def __init__(self, name: str, value: str) -> None:
        self.name = name
        self.value = value


class _Workspace:
    def __init__(self, entries: list[dict]) -> None:
        self._entries = entries

    def list(self, rel: str = ".") -> list[dict]:
        return self._entries


class _Executor:
    def __init__(self, entries: list[dict], cookies: list[_Cookie] | None = None) -> None:
        self.workspace = _Workspace(entries)
        self.cookies = cookies or []


def _entries(*pairs: tuple[str, int]) -> list[dict]:
    return [{"name": name, "size_bytes": size} for name, size in pairs]


def test_an_unrelated_file_write_does_not_make_a_repeat_look_like_progress():
    action = ToolCall(tool_name="sandbox.exec",
                      arguments={"argv": ["python3", "-c", "import requests; requests.get(url)"]})
    before = Orchestrator._environment_digest(_Executor(_entries(("notes.txt", 10))), action)
    after = Orchestrator._environment_digest(
        _Executor(_entries(("notes.txt", 10), ("probe17.py", 900))), action)
    assert before == after


def test_editing_the_script_the_command_runs_is_a_changed_state():
    action = ToolCall(tool_name="sandbox.exec", arguments={"argv": ["python3", "solve.py"]})
    before = Orchestrator._environment_digest(_Executor(_entries(("solve.py", 100))), action)
    after = Orchestrator._environment_digest(_Executor(_entries(("solve.py", 180))), action)
    assert before != after


def test_a_file_named_inside_a_shell_command_counts():
    action = ToolCall(tool_name="sandbox.exec",
                      arguments={"argv": ["sh", "-c", "python3 solve.py > out.txt"]})
    before = Orchestrator._environment_digest(
        _Executor(_entries(("solve.py", 100), ("out.txt", 0))), action)
    after = Orchestrator._environment_digest(
        _Executor(_entries(("solve.py", 100), ("out.txt", 42))), action)
    assert before != after


def test_the_session_still_counts():
    action = ToolCall(tool_name="web.request", arguments={"url": "http://target/"})
    anonymous = Orchestrator._environment_digest(_Executor([]), action)
    logged_in = Orchestrator._environment_digest(
        _Executor([], [_Cookie("session", "eyJ1c2VyIjoiYWRtaW4ifQ.sig")]), action)
    assert anonymous != logged_in
