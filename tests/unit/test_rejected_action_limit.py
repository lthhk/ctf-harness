"""A model that keeps re-picking a refused request must not spend the budget.

The stall rule refuses the same request after a few identical results.  A
model that ignores the refusal re-picks it every turn, and the run burns its
whole budget on a request that is never sent.
"""
from __future__ import annotations

from ctf_harness.core.progress import ProgressTracker
from ctf_harness.models.tool import ToolCall


def test_a_refused_action_is_counted():
    tracker = ProgressTracker()
    action = ToolCall(tool_name="web.request", arguments={"url": "http://target/x"})
    assert tracker.note_rejected(action) == 1
    assert tracker.note_rejected(action) == 2


def test_another_action_has_its_own_count():
    tracker = ProgressTracker()
    first = ToolCall(tool_name="web.request", arguments={"url": "http://target/x"})
    second = ToolCall(tool_name="web.request", arguments={"url": "http://target/y"})
    tracker.note_rejected(first)
    assert tracker.note_rejected(second) == 1
