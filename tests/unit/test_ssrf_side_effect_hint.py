"""The server-side request already happened - the model has to hear it.

A profile update that carries a localhost URL in a URL field is the one
request of the whole chain.  The response is an ordinary 200, so the model
posts the same form again and again instead of logging in as the account it
just changed.  The observation has to say that the fetch went out.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_tool_observation

SUMMARY = ("HTTP 200 POST http://target/profile\n"
           "Content-Type: text/html; charset=utf-8\n\n<html><body>ok</body></html>")


def test_a_localhost_url_in_a_field_says_the_fetch_went_out():
    reduced = reduce_tool_observation(
        "web.request", SUMMARY, b"<html><body>ok</body></html>",
        [("profile_picture_url", "http://localhost/reset_password?username=admin&newpassword=pw")],
    )
    assert "ssrf_done:" in reduced
    assert "/reset_password" in reduced
    assert "已经生效" in reduced


def test_a_public_url_is_not_an_ssrf_hint():
    reduced = reduce_tool_observation(
        "web.request", SUMMARY, b"<html><body>ok</body></html>",
        [("profile_picture_url", "http://example.com/pic.png")],
    )
    assert "ssrf_done:" not in reduced


def test_a_failed_request_does_not_claim_the_fetch_went_out():
    reduced = reduce_tool_observation(
        "web.request", "HTTP 400 POST http://target/profile\n\nbad",
        b"bad", [("profile_picture_url", "http://localhost/reset_password")],
    )
    assert "ssrf_done:" not in reduced


def test_a_request_without_a_url_field_has_no_hint():
    reduced = reduce_tool_observation(
        "web.request", SUMMARY, b"<html><body>ok</body></html>",
        [("username", "bob")],
    )
    assert "ssrf_done:" not in reduced
