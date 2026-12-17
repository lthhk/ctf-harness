"""A flag the model just sent is not a finding.

Sending ``FLAG{test}`` as a probe and seeing it reflected back produced a
candidate list with the model's own words in it, and the model submitted it.
"""
from __future__ import annotations

from ctf_harness.core.orchestrator import _drop_echoed_candidates, _request_text
from ctf_harness.models.tool import ToolCall


def test_the_request_text_holds_everything_the_model_sent():
    action = ToolCall(tool_name="web.request", arguments={
        "url": "http://target/greet/",
        "params": {"name": "FLAG{test}"},
        "data": "body",
    })
    text = _request_text(action)
    assert "FLAG{test}" in text
    assert "body" in text


def test_an_echoed_candidate_is_dropped_from_the_candidate_list():
    summary = (
        "HTTP 200 http://target/greet/\n"
        "flag_candidates: FLAG{test}\n"
        "visible_text: Hello, FLAG{test}"
    )
    reduced = _drop_echoed_candidates(summary, "FLAG{test}")
    assert "flag_candidates:" not in reduced
    # The observation itself stays: the model has to see what happened.
    assert "visible_text: Hello, FLAG{test}" in reduced


def test_a_candidate_the_target_produced_is_kept():
    summary = "HTTP 200\nflag_candidates: FLAG{real}\nvisible_text: Hello, FLAG{real}"
    reduced = _drop_echoed_candidates(summary, "FLAG{test}")
    assert "flag_candidates: FLAG{real}" in reduced


def test_only_the_candidates_line_is_touched():
    summary = "HTTP 200\nflag_candidates: FLAG{test}\nvisible_text: FLAG{test}"
    reduced = _drop_echoed_candidates(summary, "FLAG{test}")
    assert "visible_text: FLAG{test}" in reduced
