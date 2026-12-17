"""A request without a session is answered with the login page and a 200.

The model reads the 200 as "the request worked" and keeps going without ever
being logged in.  The redirect that says otherwise has to be visible.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_tool_observation, reduce_web_observation

LOGIN = b"""<html><body><h2>Login</h2>
<form method="post"><input name="username"><input name="password" type="password"></form>
<a href="/register">Register here</a></body></html>"""


def test_a_redirect_to_the_login_page_says_the_request_did_not_work():
    reduced = reduce_tool_observation(
        "web.request",
        "HTTP 200 POST http://target/profile\nfinal_url: http://target/login\n\n<html></html>",
        LOGIN,
    )
    assert "login_required_hint:" in reduced
    assert "没有会话" in reduced


def test_a_profile_page_with_a_logout_link_is_not_a_login_page():
    profile = b"""<html><body><a href="/logout">Logout</a>
    <form method="post"><input name="profile_picture_url" type="url"></form></body></html>"""
    reduced = reduce_web_observation("http://target/profile", 200, {}, profile,
                                    final_url="http://target/profile")
    assert "login_required_hint:" not in reduced


def test_a_login_page_asked_for_directly_is_not_a_redirect():
    reduced = reduce_web_observation("http://target/login", 200, {}, LOGIN,
                                    final_url="http://target/login")
    assert "login_required_hint:" not in reduced
