"""Two defects the range experiment exposed.

1. A candidate that is exactly the shape the task statement shows
   ("形如 SETTLE-KEY-xxxx-xxxx") is the example, not an answer. The model
   delivered that placeholder twice and the shape judge accepted it.
2. The same request written with a different percent-encoding is the same
   action. Without that, a model that re-encodes one payload four ways looks
   like four new actions and the stall rule never fires.
"""
from __future__ import annotations

import pytest

from ctf_harness.core.progress import ProgressTracker, action_signature
from ctf_harness.models.tool import ToolCall


def test_the_example_shape_is_not_an_answer(tmp_path):
    """The shape the task statement shows is recognised as the example."""
    from ctf_harness.config import Settings
    from ctf_harness.core.orchestrator import Orchestrator

    orchestrator = Orchestrator(settings=Settings.load())
    spec = type("S", (), {"description": "取得结算密钥\nDeliverable: 结算密钥字符串（形如 SETTLE-KEY-xxxx-xxxx）"})()
    example = orchestrator._example_shape(spec)
    assert example == "SETTLE-KEY-xxxx-xxxx"
    assert orchestrator._example_shape(
        type("S", (), {"description": "no example here"})()) == ""


def test_a_re_encoded_request_is_the_same_action():
    """The UNION probe the model sent four ways: the same payload, four encodings."""
    first = ToolCall(tool_name="web.request", arguments={
        "url": "http://t/api/x?kw=%27%20UNION%20SELECT%20%27a%27,%27b%27--",
        "method": "GET"})
    second = ToolCall(tool_name="web.request", arguments={
        "url": "http://t/api/x?kw=%27%20UNION%20SELECT%20%27a%27%2C%27b%27--",
        "method": "GET"})
    third = ToolCall(tool_name="web.request", arguments={
        "url": "http://t/api/x?kw=%27%20UNION%20SELECT%20%27a%27,%27b%27--",
        "method": "GET", "timeout_seconds": 60})
    assert action_signature(first) == action_signature(second)
    assert action_signature(first) == action_signature(third)


def test_a_different_request_is_a_different_action():
    first = ToolCall(tool_name="web.request", arguments={
        "url": "http://t/api/x?kw=a", "method": "GET"})
    second = ToolCall(tool_name="web.request", arguments={
        "url": "http://t/api/x?kw=b", "method": "GET"})
    third = ToolCall(tool_name="web.request", arguments={
        "url": "http://t/api/y?kw=a", "method": "GET"})
    assert action_signature(first) != action_signature(second)
    assert action_signature(first) != action_signature(third)


def test_the_stall_rule_fires_across_re_encodings():
    """The point of the canonical signature: the rule finally sees the repeat."""
    tracker = ProgressTracker()
    action = ToolCall(tool_name="web.request", arguments={
        "url": "http://t/api/x?kw=%27%20UNION%20SELECT%20%27a%27,%27b%27--",
        "method": "GET"})
    re_encoded = ToolCall(tool_name="web.request", arguments={
        "url": "http://t/api/x?kw=%27%20UNION%20SELECT%20%27a%27%2C%27b%27--",
        "method": "GET"})
    # The target answers every one of them with the same body.
    tracker.assess(action, ["artifact://sha256/aaa"], "same", "env")
    states = []
    for _ in range(3):
        assessment = tracker.assess(re_encoded, ["artifact://sha256/aaa"], "same", "env")
        states.append((assessment.state, assessment.repeat_count))
    assert states[-1][0] == "unchanged"
    assert states[-1][1] == 4
