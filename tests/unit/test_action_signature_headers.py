"""The Host header is part of the request, so it is part of the action.

Without the headers, a model that keeps changing only the Host header looks
like it is exploring, and the stall rule never sees the loop.
"""
from __future__ import annotations

from ctf_harness.core.progress import ProgressTracker, action_signature
from ctf_harness.models.tool import ToolCall


def _call(headers: dict[str, str]) -> ToolCall:
    return ToolCall(tool_name="web.request", arguments={
        "url": "http://203.0.113.249:32871/greet/",
        "method": "GET",
        "headers": headers,
    })


def test_a_different_host_header_is_a_different_action():
    first = action_signature(_call({"Host": "localhost"}))
    second = action_signature(_call({"Host": "127.0.0.1"}))
    assert first != second


def test_the_same_host_header_is_the_same_action():
    assert action_signature(_call({"Host": "localhost"})) == action_signature(_call({"Host": "localhost"}))


def test_header_order_does_not_matter():
    first = action_signature(_call({"Host": "localhost", "X-A": "1"}))
    second = action_signature(_call({"X-A": "1", "Host": "localhost"}))
    assert first == second


def test_the_stall_rule_fires_when_only_the_host_header_repeats():
    tracker = ProgressTracker()
    action = _call({"Host": "localhost"})
    first = tracker.assess(action, ["artifact://sha256/a"], "same", "env", fingerprint="fp")
    second = tracker.assess(action, ["artifact://sha256/b"], "same", "env", fingerprint="fp")
    assert second.state == "unchanged" and second.repeat_count == 2
    assert tracker.should_hint(second)
