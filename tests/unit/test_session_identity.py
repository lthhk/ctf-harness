"""A session cookie that changes on every write must not hide a stall.

The application re-signs its session cookie on every request, so the raw
value differs after every response even when the session means the same
thing.  The environment identity has to be the payload - the part that says
who is logged in - or a model that keeps posting the same form never gets
stopped.
"""
from __future__ import annotations

import base64
import json

from ctf_harness.core.orchestrator import _session_identity


def _cookie(payload: dict, signature: str = "one") -> str:
    head = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{head}.{signature}"


def test_two_signatures_of_the_same_session_are_the_same_identity():
    first = _cookie({"username": "ua8a61"}, "signature-one")
    second = _cookie({"username": "ua8a61"}, "signature-two")
    assert first != second
    assert _session_identity(first) == _session_identity(second)


def test_a_different_identity_is_a_different_identity():
    assert _session_identity(_cookie({"username": "a"})) != _session_identity(
        _cookie({"username": "b"}))


def test_an_opaque_cookie_is_kept_as_it_is():
    assert _session_identity("abcdef123456") == "abcdef123456"


def test_a_cookie_without_a_payload_is_kept_as_it_is():
    assert _session_identity("") == ""
