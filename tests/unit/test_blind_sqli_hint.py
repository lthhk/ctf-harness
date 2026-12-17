"""Blind SQL injection: cut the search space in half, do not scan it.

A character-by-character sweep of the printable alphabet costs 62 requests
per position - two thousand for one password, which does not fit in a run.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

BLIND = b"""<html><body>This user exists
SQL error: You have an error in your SQL syntax near 'x'
</body></html>"""


def test_a_blind_injection_gets_the_binary_search_hint():
    reduced = reduce_web_observation("http://target/?q=x", 200, {}, BLIND)
    assert "blind_sqli_hint:" in reduced
    assert "二分" in reduced
    assert "ORD(SUBSTRING" in reduced


def test_an_ordinary_page_has_no_blind_hint():
    reduced = reduce_web_observation("http://target/", 200, {}, b"<html><body>hi</body></html>")
    assert "blind_sqli_hint:" not in reduced
