"""A value assigned in a file is usually an input, not the answer.

The value the page compares against is something the visitor has to send
back.  Submitting it as the answer wastes the run; the answer is what the
page prints after the comparison succeeds.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

INC = b'<?\n$secret = "FOEIUWGHFEEUHOFUOIU";\n?>\n'


def test_an_assignment_is_called_out():
    reduced = reduce_web_observation("http://target/includes/secret.inc", 200, {}, INC)
    assert "assignment_hint:" in reduced
    assert "FOEIUWGHFEEUHOFUOIU" in reduced


def test_a_page_without_an_assignment_has_no_hint():
    reduced = reduce_web_observation("http://target/", 200, {}, b"<html><body>hi</body></html>")
    assert "assignment_hint:" not in reduced
