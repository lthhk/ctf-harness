"""A candidate in hand and nobody handed it over is a task already solved.

Locating a candidate is not accepting it - the judge only rules on what the
model submits.  A pending candidate that is not stated at the top of the
state prompt is one the model walks past: it keeps solving a task it has
already solved, and the run ends without a verified answer.
"""
from __future__ import annotations

from ctf_harness.core.context_manager import _pending_delivery
from ctf_harness.models.run import RunState


def test_a_located_candidate_is_stated():
    state = RunState(run_id="R-test")
    state.candidate_flag = "FLAG{abc}"
    text = _pending_delivery(state)
    assert "FLAG{abc}" in text
    assert "candidate.submit" in text


def test_a_run_without_a_candidate_says_nothing():
    assert _pending_delivery(RunState(run_id="R-test")) == ""


def test_a_submitted_candidate_is_no_longer_pending():
    state = RunState(run_id="R-test")
    state.candidate_flag = "FLAG{abc}"

    class _Cand:
        candidate_value = "FLAG{abc}"

    state.candidates = [_Cand()]
    assert _pending_delivery(state) == ""
