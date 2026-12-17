"""The value a script labels as its answer must survive a capped observation.

An extraction script prints progress lines before the result, so the labelled
value sits at the end - exactly where the observation is cut. The locator then
matches a truncated prefix of the deliverable.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_tool_observation

OUTPUT = (
    b"baseline: 1.10s\n"
    b"Password so far: f\nPassword so far: fD\nPassword so far: fDG\n"
    b"PASSWORD: fDGn2A6Gsc0BUp3bZw0RNXpg0PZt40op\n"
)


def test_the_labelled_answer_is_lifted_to_the_front():
    reduced = reduce_tool_observation("sandbox.exec", "baseline: 1.10s\n...", OUTPUT)
    # The value is lifted to the front either way; what changed is that a value
    # which is not flag-shaped is no longer offered for submission.
    assert reduced.startswith("script_value:")
    assert "fDGn2A6Gsc0BUp3bZw0RNXpg0PZt40op" in reduced.splitlines()[0]


def test_the_last_labelled_value_wins():
    body = b"PASSWORD: aaaaaaaaaaaaaaaaaaaaaaaa\nPASSWORD: bbbbbbbbbbbbbbbbbbbbbbbb\n"
    reduced = reduce_tool_observation("sandbox.exec", "x", body)
    assert "bbbbbbbbbbbbbbbbbbbbbbbb" in reduced.splitlines()[0]


def test_output_without_a_label_is_untouched():
    reduced = reduce_tool_observation("sandbox.exec", "hello\n", b"hello\n")
    assert "script_answer:" not in reduced


def test_a_flag_shaped_value_is_still_presented_as_the_answer():
    body = b"progress: 3/10\nFLAG: FLAG{6cc35c705e8de265e6b}\n"
    reduced = reduce_tool_observation("sandbox.exec", "x", body,
                                     flag_pattern=r"FLAG\{[^}]+\}")
    first = reduced.splitlines()[0]
    assert first.startswith("script_answer:")
    assert "candidate.submit" in first


def test_a_value_that_is_not_the_deliverable_is_not_offered_for_submission():
    # A Werkzeug debugger prints `SECRET: <hex>`.  The old text told the model
    # to submit that whole string, which is a value the target never returned.
    body = b"SECRET: 8f3c1a0b9d2e4f6a7b8c9d0e1f2a3b4c\n"
    reduced = reduce_tool_observation("sandbox.exec", "x", body,
                                     flag_pattern=r"FLAG\{[^}]+\}")
    first = reduced.splitlines()[0]
    assert first.startswith("script_value:")
    assert "candidate.submit" not in first
    assert "8f3c1a0b9d2e4f6a7b8c9d0e1f2a3b4c" in first


def test_output_without_a_label_carries_neither_line():
    reduced = reduce_tool_observation("sandbox.exec", "hello\n", b"hello\n")
    assert "script_value:" not in reduced
