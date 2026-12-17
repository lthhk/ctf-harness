"""The target's two facts often arrive in two different responses.

"You can't use 'alert'" comes back from the payload that tried to alert;
"you did an alert with TypeError instead of 'XSS'" comes back from the
harmless probe.  The payload has to satisfy both, so the harness keeps both.
"""
from __future__ import annotations

from ctf_harness.core.target_memory import TargetMemory


def test_nothing_is_known_before_the_target_says_something():
    memory = TargetMemory()
    memory.note("Let the game begin. Good Luck")
    assert memory.payload_hint() == ""


def test_the_blocked_keyword_alone_is_not_enough():
    memory = TargetMemory()
    memory.note("Sorry you can't use: 'alert'")
    assert memory.blocked == "alert"
    assert memory.payload_hint() == ""


def test_the_two_facts_together_give_a_payload_hint():
    memory = TargetMemory()
    memory.note("Oops! You did an alert with TypeError: boom. instead of \"XSS\"")
    memory.note("Sorry you can't use: 'alert'")
    hint = memory.payload_hint()
    assert "alert" in hint
    assert '"XSS"' in hint
    assert "变形" in hint


def test_the_facts_are_remembered_whatever_the_order_is():
    memory = TargetMemory()
    memory.note("Sorry you can't use: 'alert'")
    memory.note("Oops! You did an alert with TypeError: boom. instead of \"XSS\"")
    assert memory.payload_hint() != ""
