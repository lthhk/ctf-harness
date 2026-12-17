"""A flag the model has already read has to be submitted.

The response contained the delivery and the model kept exploring for twelve
more turns, holding the answer the whole time.  The harness found the
candidate; saying so is what ends the run.
"""
from __future__ import annotations

from ctf_harness.core.orchestrator import _candidate_found_feedback


def test_the_feedback_names_the_tool_and_the_flag():
    text = _candidate_found_feedback("FLAG{abc123}")
    assert "candidate.submit" in text
    assert "FLAG{abc123}" in text
    assert "finish" in text


def test_the_feedback_tells_the_model_to_stop_exploring():
    text = _candidate_found_feedback("FLAG{abc123}")
    assert "不要" in text
