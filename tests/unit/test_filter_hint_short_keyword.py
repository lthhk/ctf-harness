"""A blocked keyword of one character must not crash the observation.

The real failure: a page said the character `<` was blocked.  The bypass
hint split the keyword into two halves and read the second one, which raised
IndexError inside the observation reducer.  The exception left the main loop,
so the run ended FAILED / harness_error after four tool calls - a page that
merely mentioned a single blocked character took the whole run down.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_tool_observation


def _summary(body: str) -> str:
    return ("HTTP 200 GET http://target/page?name=%3Cscript%3E\n"
            "Content-Type: text/html; charset=utf-8\n\n" + body)


def test_a_one_character_blocked_keyword_does_not_raise():
    body = ("<html><body><p>You can't use '<' in this field.</p>"
            "<script>alert('XSS')</script></body></html>")
    reduced = reduce_tool_observation(
        "web.request", _summary(body), body.encode("utf-8"),
        [("name", "%3C")], meta={})
    assert "filter_hint" in reduced
    assert "unicode" in reduced


def test_a_multi_character_blocked_keyword_still_names_both_halves():
    body = "<html><body><p>The keyword 'script' is blocked.</p></body></html>"
    reduced = reduce_tool_observation(
        "web.request", _summary(body), body.encode("utf-8"),
        [("name", "script")], meta={})
    assert "filter_hint" in reduced
    assert "'s'" in reduced and "cript" in reduced
