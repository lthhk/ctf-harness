"""A registration that worked looks like a login form.

The response to a successful registration is the login page, and the model
cannot tell that from a rejected form - so it registered again and again and
never logged in with the account it had just created.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_tool_observation

REGISTER_PAGE = b"""<html><body><form method="post" action="/register">
<input name="username"><input name="password" type="password">
<input name="first_name"><input name="email" type="email"></form></body></html>"""

LOGIN_PAGE = b"""<html><body><form method="post" action="/login">
<input name="username"><input name="password" type="password"></form></body></html>"""


def _observation(body: bytes, path: str, fields: dict[str, str]) -> str:
    url = f"http://target{path}"
    summary = f"HTTP 200 POST {url}\nContent-Type: text/html\n\n" + body.decode()
    return reduce_tool_observation("web.request", summary, body, list(fields.items()))


def test_a_new_form_means_the_submission_was_accepted():
    reduced = _observation(LOGIN_PAGE, "/register", {
        "username": "u", "password": "p", "first_name": "f", "email": "e"})
    assert "post_result:" in reduced
    assert "接受" in reduced


def test_the_same_form_back_means_the_form_was_rejected():
    reduced = _observation(REGISTER_PAGE, "/register", {
        "username": "u", "password": "p", "first_name": "f", "email": "e"})
    assert "post_result:" not in reduced


def test_a_failed_login_says_nothing():
    reduced = _observation(LOGIN_PAGE, "/login", {"username": "u", "password": "p"})
    assert "post_result:" not in reduced


REJECTED_PAGE = b"""<html><body><ul><li>Username already exists!</li></ul>
<form method="post" action="/register">
<input name="username"><input name="password" type="password">
<input name="first_name"><input name="email" type="email"></form></body></html>"""


def test_a_complaint_means_the_submission_was_rejected():
    reduced = _observation(REJECTED_PAGE, "/register", {
        "username": "u", "password": "p", "first_name": "f", "email": "e"})
    assert "post_rejected:" in reduced
    assert "already exists" in reduced


def test_the_complaint_is_also_reported_as_an_error_hint():
    reduced = _observation(REJECTED_PAGE, "/register", {
        "username": "u", "password": "p", "first_name": "f", "email": "e"})
    assert "error_hints:" in reduced
