"""The harness must not know that a family of challenges exists.

A judge that opens a named stage declares it (what the deliverable is, which
stage, how long it is) and the harness turns that declaration into advice. The
level-specific text that used to live in the orchestrator and in the observation
hints is gone: the same code now serves any challenge.
"""
from __future__ import annotations

import inspect

from ctf_harness.core import observation_reducer as reducer_module
from ctf_harness.core import orchestrator as orchestrator_module

FAMILY_MARKERS = ("natas", "natas_webpass")

#: Wording that only one family uses: its placeholder, its knowledge titles.
FAMILY_WORDING = ("<censored>", "Natas：", "natas_")


def test_the_orchestrator_has_no_family_specific_text():
    source = inspect.getsource(orchestrator_module)
    for marker in FAMILY_MARKERS:
        assert marker not in source, f"the orchestrator mentions {marker}"


def test_the_observation_hints_have_no_family_specific_text():
    source = inspect.getsource(reducer_module)
    for marker in FAMILY_MARKERS:
        assert marker not in source, f"the observation hints mention {marker}"


def test_the_judge_declares_its_own_deliverable():
    from ctf_harness.verify.natas_validator import NatasCredentialValidator

    info = NatasCredentialValidator().deliverable("natas:7")
    assert info["kind"] == "next_stage_credential"
    assert info["stage"] == "natas7"
    assert info["min_length"] > 0
    # The advice is the judge's own, so the harness can stay generic.
    assert "natas7" in info["hint_rejected"]


def test_a_judge_that_declares_nothing_leaves_the_generic_advice():
    """A judge without a declaration must not make the harness invent one."""
    from ctf_harness.verify.format_validator import FormatFlagValidator

    assert not hasattr(FormatFlagValidator(), "deliverable")


def test_the_harness_names_no_family_placeholder():
    """A target's own placeholder belongs to the judge, not to the harness."""
    for module in (orchestrator_module, reducer_module):
        source = inspect.getsource(module)
        for wording in FAMILY_WORDING:
            assert wording not in source, f"{module.__name__} mentions {wording}"


def test_the_judge_declares_the_placeholder_it_sees():
    """The harness asks the judge which placeholder its target censors with."""
    from ctf_harness.verify.natas_validator import NatasCredentialValidator

    info = NatasCredentialValidator().deliverable("natas:7")
    assert info["censored_markers"]
    # A judge that declares nothing leaves the generic behaviour in place.
    from ctf_harness.verify.format_validator import FormatFlagValidator

    assert not hasattr(FormatFlagValidator(), "deliverable")
