"""The headers that made the target answer have to keep coming.

The model finds the right header once - Django only accepts a host on its
allow-list - and then sends the next request without it.  The answer looks
like a wrong URL, so the model starts guessing paths instead.
"""
from __future__ import annotations

from ctf_harness.core.request_memory import RequestMemory


def test_a_failing_request_without_the_working_header_gets_a_hint():
    memory = RequestMemory()
    memory.note("http://203.0.113.249:32871/", {"Host": "localhost"}, 200)
    hint = memory.hint("http://203.0.113.249:32871/greet/", {}, 400)
    assert "Host: localhost" in hint
    assert "不要再改 URL" in hint


def test_a_request_that_carries_the_header_earns_no_hint():
    memory = RequestMemory()
    memory.note("http://target/", {"Host": "localhost"}, 200)
    assert memory.hint("http://target/greet/", {"Host": "localhost"}, 400) == ""


def test_a_successful_request_earns_no_hint():
    memory = RequestMemory()
    memory.note("http://target/", {"Host": "localhost"}, 200)
    assert memory.hint("http://target/", {"Host": "localhost"}, 200) == ""


def test_the_hint_is_given_once_per_host():
    memory = RequestMemory()
    memory.note("http://target/", {"Host": "localhost"}, 200)
    assert memory.hint("http://target/a", {}, 400)
    assert memory.hint("http://target/b", {}, 400) == ""


def test_a_host_without_a_working_header_has_nothing_to_say():
    memory = RequestMemory()
    assert memory.hint("http://other/", {}, 400) == ""


def test_headers_of_a_failing_request_are_not_remembered():
    memory = RequestMemory()
    memory.note("http://target/", {"Host": "wrong"}, 400)
    assert memory.hint("http://target/", {}, 400) == ""
