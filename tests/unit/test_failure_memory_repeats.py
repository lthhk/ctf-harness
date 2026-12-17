"""The same error twice in a row is not progress.

A model that runs the same broken script again and again burns the run's
budget on a failure it has already seen.  The memory notices the error, not
the action: the script changes between runs, the exception does not.
"""
from __future__ import annotations

from ctf_harness.core.failure_memory import FailureMemory
from ctf_harness.models.tool import ToolCall


def _call(name: str, arguments: dict) -> ToolCall:
    return ToolCall(tool_name=name, arguments=arguments)


def test_the_same_error_in_two_different_actions_is_reported():
    memory = FailureMemory(max_repeats=2)
    summary = ("Traceback (most recent call last):\n"
               "  File \"exploit.py\", line 50, in <module>\n"
               "TypeError: unsupported operand type(s) for -: 'int' and 'NoneType'")
    first = memory.record(_call("sandbox.exec", {"argv": ["python3", "a.py"]}),
                          "tool_error", summary)
    second = memory.record(_call("sandbox.exec", {"argv": ["python3", "b.py"]}),
                           "tool_error", summary)
    assert first is None
    assert second is not None
    assert "TypeError" in second
    assert "已经出现 2 次" in second


def test_different_errors_are_not_counted_together():
    memory = FailureMemory(max_repeats=2)
    memory.record(_call("sandbox.exec", {"argv": ["python3", "a.py"]}), "tool_error",
                  "TypeError: unsupported operand type(s) for -: 'int' and 'NoneType'")
    hint = memory.record(_call("sandbox.exec", {"argv": ["python3", "b.py"]}), "tool_error",
                         "ValueError: invalid literal for int()")
    assert hint is None
