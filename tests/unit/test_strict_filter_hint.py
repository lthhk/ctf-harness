"""A stricter filter is not the end: the allowed characters are the clue.

The page says it filters "even more" characters.  What is left - spaces,
$, (), <, >, backslash, newline - is enough for command substitution,
$IFS and line breaks, as long as you know whether the input ends up
inside quotes.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

STRICT = b"<html><body>For security reasons, we now filter even more on certain characters</body></html>"


def test_a_strict_filter_gets_the_remaining_tools():
    reduced = reduce_web_observation("http://target/", 200, {}, STRICT)
    assert "strict_filter_hint:" in reduced
    # The decisive facts: which characters survive, and where to look it up.
    assert "换行" in reduced
    assert "knowledge.lookup" in reduced


def test_a_normal_page_has_no_strict_filter_hint():
    reduced = reduce_web_observation("http://target/", 200, {}, b"<html><body>hi</body></html>")
    assert "strict_filter_hint:" not in reduced
