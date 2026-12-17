"""When the server says what it refuses, that sentence is the shortcut.

The page answered "Sorry you can't use: 'alert'" and the model repeated the
same payload five times: the sentence was one line of the page text, not
something the observation called out.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation


def _page(message: str) -> bytes:
    return f"<html><body><div>{message}</div></body></html>".encode()


def test_the_blocked_keyword_is_called_out():
    reduced = reduce_web_observation("http://target/page", 200, {}, _page("Sorry you can't use: 'alert'"))
    assert "filter_hint:" in reduced
    assert "'alert'" in reduced


def test_a_not_allowed_phrase_is_understood():
    reduced = reduce_web_observation("http://target/page", 200, {}, _page("'script' is not allowed"))
    assert "filter_hint:" in reduced
    assert "script" in reduced


def test_a_keyword_blocked_message_is_understood():
    reduced = reduce_web_observation("http://target/page", 200, {},
                                     _page("keyword 'onerror' is blocked"))
    assert "filter_hint:" in reduced
    assert "onerror" in reduced


def test_an_ordinary_page_has_no_filter_hint():
    reduced = reduce_web_observation("http://target/page", 200, {}, _page("Welcome to the demo"))
    assert "filter_hint:" not in reduced


def test_a_sentence_fragment_is_not_taken_for_a_keyword():
    reduced = reduce_web_observation("http://target/page", 200, {},
                                     _page("you can't use the default credentials here"))
    assert "filter_hint:" not in reduced


def test_the_expected_behaviour_is_called_out():
    page = _page('Oops! You did an alert with TypeError: boom. instead of "XSS"')
    reduced = reduce_web_observation("http://target/page", 200, {}, page)
    assert "behavior_hint:" in reduced
    assert 'alert("XSS")' in reduced


def test_a_page_without_an_expectation_has_no_behaviour_hint():
    reduced = reduce_web_observation("http://target/page", 200, {}, _page("Let the game begin."))
    assert "behavior_hint:" not in reduced
