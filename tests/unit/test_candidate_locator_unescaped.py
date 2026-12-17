"""A candidate that sits in the middle of a line is still a candidate.

The locator searches the observation with re.search(..., MULTILINE): a
pattern with ^ and $ anchors only matches a candidate that owns its line.
The Natas password arrives inside the output of a command
("... VUMQDmu... African Africans ..."), so an anchored pattern never finds
it and the agent is never told to submit it.
"""
from __future__ import annotations

import re


def test_an_unanchored_pattern_finds_a_candidate_inside_a_line():
    text = "visible_text: VUMQDmuITOEHzhviLE5V0VG9cPMQkyxd African Africans"
    assert re.search(r"[A-Za-z0-9]{24,64}", text)


def test_an_anchored_pattern_misses_it():
    text = "visible_text: VUMQDmuITOEHzhviLE5V0VG9cPMQkyxd African Africans"
    assert not re.search(r"^[A-Za-z0-9]{24,64}$", text, re.MULTILINE)


def test_the_shape_check_still_anchors():
    from ctf_harness.verify.natas_validator import NatasCredentialValidator
    validator = NatasCredentialValidator()
    assert validator.format_valid("VUMQDmuITOEHzhviLE5V0VG9cPMQkyxd", r"[A-Za-z0-9]{24,64}")
    assert not validator.format_valid("natas11", r"[A-Za-z0-9]{24,64}")
