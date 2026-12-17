"""A name that is already taken cannot be registered again.

The model registers, is refused, and then uses the account it never got, so
every later request goes out without a session.  The refusal has to become a
fact the model keeps seeing.
"""
from __future__ import annotations

from ctf_harness.core.orchestrator import _taken_username_fact


class _Action:
    def __init__(self, arguments):
        self.arguments = arguments


def test_a_refused_registration_names_the_account():
    action = _Action({"method": "POST", "params": {
        "username": "test", "password": "test", "first_name": "t",
        "last_name": "t", "email": "t@t.com",
    }})
    summary = ("error_hints: Username already exists!\n"
               "post_rejected: 服务器把你的表单退回来了（Username already exists!）")
    statement = _taken_username_fact(action, summary)
    assert statement is not None
    assert "test" in statement
    assert "已经被占用" in statement


def test_an_accepted_registration_has_no_fact():
    action = _Action({"method": "POST", "params": {"username": "u1"}})
    assert _taken_username_fact(action, "post_result: 服务器给了你另一个表单") is None
