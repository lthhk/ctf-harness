"""The filter refused a separator: use a different one.

"Input contains an illegal character" is not a dead end - it says the target
filters specific characters.  Newline, the option trick and the other
separators usually get through.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

BLOCKED = b"<html><body>Output: Input contains an illegal character!</body></html>"


def test_a_blocked_separator_suggests_another_one():
    reduced = reduce_web_observation("http://target/?needle=x", 200, {}, BLOCKED)
    assert "separator_hint:" in reduced
    # Newline and the option trick are the two ways past a separator filter.
    assert "换行" in reduced
    assert "-e" in reduced


def test_a_normal_page_has_no_separator_hint():
    reduced = reduce_web_observation("http://target/", 200, {}, b"<html><body>ok</body></html>")
    assert "separator_hint:" not in reduced
