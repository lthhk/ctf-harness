"""A model that keeps sending the same request has to be stopped.

The hint in the context was ignored: the model fetched the same stylesheet
five times.  After a few identical results the harness refuses to send the
request again, so the next turn has to be a different action.
"""
from __future__ import annotations

from ctf_harness.core.progress import ProgressTracker
from ctf_harness.models.tool import ToolCall


def test_the_stall_is_counted_for_the_same_action():
    tracker = ProgressTracker()
    action = ToolCall(tool_name="web.request", arguments={"url": "http://target/style.css"})
    assert tracker.stalled_runs(action) == 0
    tracker.assess(action, ["artifact://sha256/a"], "same", "env", fingerprint="fp")
    assert tracker.stalled_runs(action) == 0
    tracker.assess(action, ["artifact://sha256/b"], "same", "env", fingerprint="fp")
    assert tracker.stalled_runs(action) == 2
    tracker.assess(action, ["artifact://sha256/c"], "same", "env", fingerprint="fp")
    assert tracker.stalled_runs(action) == 3


def test_a_new_observation_breaks_the_run():
    tracker = ProgressTracker()
    action = ToolCall(tool_name="web.request", arguments={"url": "http://target/style.css"})
    tracker.assess(action, ["artifact://sha256/a"], "same", "env", fingerprint="fp")
    tracker.assess(action, ["artifact://sha256/b"], "same", "env", fingerprint="fp")
    tracker.assess(action, ["artifact://sha256/c"], "different", "env", fingerprint="other")
    # The trailing run is one long: the last execution is the first of its kind.
    assert tracker.stalled_runs(action) == 1


def test_another_action_is_not_counted():
    tracker = ProgressTracker()
    first = ToolCall(tool_name="web.request", arguments={"url": "http://target/a"})
    second = ToolCall(tool_name="web.request", arguments={"url": "http://target/b"})
    tracker.assess(first, ["artifact://sha256/a"], "same", "env", fingerprint="fp")
    tracker.assess(first, ["artifact://sha256/b"], "same", "env", fingerprint="fp")
    tracker.assess(second, ["artifact://sha256/c"], "same", "env", fingerprint="fp")
    assert tracker.stalled_runs(second) == 0
