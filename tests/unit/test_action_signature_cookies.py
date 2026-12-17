"""An explicit Cookie header is part of the request, so it is part of the action.

A model that re-fetches a page with a fresh session cookie is doing something
new; without the cookies in the signature that request looked exactly like the
one the stall rule had already refused.
"""
from __future__ import annotations

from ctf_harness.core.progress import action_signature
from ctf_harness.models.tool import ToolCall


def _call(**arguments) -> ToolCall:
    return ToolCall(tool_name="web.request", arguments={
        "url": "http://203.0.113.249:32954/sku_system.php",
        "method": "GET",
        **arguments,
    })


def test_a_fresh_session_cookie_is_a_different_action():
    first = action_signature(_call(cookies={"session": "aaa"}))
    second = action_signature(_call(cookies={"session": "bbb"}))
    assert first != second


def test_the_same_cookie_is_the_same_action():
    assert action_signature(_call(cookies={"session": "aaa"})) == \
        action_signature(_call(cookies={"session": "aaa"}))


def test_a_json_body_and_a_raw_body_are_part_of_the_action():
    plain = action_signature(_call())
    as_json = action_signature(_call(json={"callback_url": "http://127.0.0.1:8080/"}))
    as_bytes = action_signature(_call(body_base64="AAEC"))
    assert len({plain, as_json, as_bytes}) == 3
