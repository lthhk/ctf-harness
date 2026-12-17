"""A response that is not HTML still has to be readable.

An HTML parser drops what it does not understand: a PHP include file
("<? $secret = \"...\"; ?>") is read as a processing instruction and
disappears, so the model never sees the value it just fetched.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

PHP = b'<?\n$secret = "FOEIUWGHFEEUHOFUOIU";\n?>\n'


def test_a_php_include_file_is_shown_as_it_arrived():
    reduced = reduce_web_observation(
        "http://target/includes/secret.inc", 200,
        {"Content-Type": "text/html; charset=UTF-8"}, PHP)
    assert "FOEIUWGHFEEUHOFUOIU" in reduced


def test_a_plain_text_response_is_shown():
    reduced = reduce_web_observation(
        "http://target/flag.txt", 200,
        {"Content-Type": "text/plain"}, b"FLAG{abc}\n")
    assert "FLAG{abc}" in reduced


def test_an_ordinary_html_page_is_still_parsed():
    reduced = reduce_web_observation(
        "http://target/", 200, {"Content-Type": "text/html"},
        b"<html><body><p>Hello</p></body></html>")
    assert "Hello" in reduced
