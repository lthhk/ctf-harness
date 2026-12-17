"""The one request of the chain has already gone out.

A password reset sent through a server-side fetch changes the password
immediately.  The next step is to log in with the values that were just sent -
the model has to be told that, with the values, or it sends the same request
again for ever.
"""
from __future__ import annotations

from ctf_harness.core.orchestrator import _ssrf_side_effect_fact


class _Action:
    def __init__(self, arguments):
        self.arguments = arguments


def test_a_password_reset_becomes_a_fact_with_the_credentials():
    action = _Action({"method": "POST", "params": {
        "first_name": "t",
        "profile_picture_url": "http://localhost/reset_password?username=admin&newpassword=pw123",
    }})
    statement = _ssrf_side_effect_fact(action, 200)
    assert statement is not None
    assert "admin" in statement
    assert "pw123" in statement
    assert "登录" in statement


def test_a_public_url_is_not_a_side_effect():
    action = _Action({"method": "POST", "params": {
        "profile_picture_url": "http://example.com/pic.png",
    }})
    assert _ssrf_side_effect_fact(action, 200) is None


def test_a_failed_request_is_not_a_side_effect():
    action = _Action({"method": "POST", "params": {
        "profile_picture_url": "http://localhost/reset_password?username=admin&newpassword=pw",
    }})
    assert _ssrf_side_effect_fact(action, 400) is None


def test_a_url_without_a_username_still_states_the_fetch():
    action = _Action({"method": "POST", "params": {
        "profile_picture_url": "http://localhost/internal/flag",
    }})
    statement = _ssrf_side_effect_fact(action, 200)
    assert statement is not None
    assert "internal/flag" in statement
