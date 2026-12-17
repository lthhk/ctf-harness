"""The artifact reference is the harness's bookkeeping, not the target's content.

A sha256 digest has the same shape as a password, so searching the
observation with the artifact reference in it locates the digest - and the
search never reaches the answer that follows it.
"""
from __future__ import annotations

import re

from ctf_harness.core.orchestrator import _ARTIFACT_REF_RE

SUMMARY = ("[tool=web.request refs=artifact://sha256/"
           "5cc77cc344ea7a92e511b8fd7e26dbb2c910c0a29ccffdb9a35f2c9e24ff90e8]\n"
           "visible_text: VUMQDmuITOEHzhviLE5V0VG9cPMQkyxd African")


def test_the_artifact_reference_is_stripped():
    haystack = _ARTIFACT_REF_RE.sub(" ", SUMMARY)
    match = re.search(r"[A-Za-z0-9]{24,64}", haystack, re.MULTILINE)
    assert match.group(0) == "VUMQDmuITOEHzhviLE5V0VG9cPMQkyxd"


def test_without_stripping_the_digest_wins():
    match = re.search(r"[A-Za-z0-9]{24,64}", SUMMARY, re.MULTILINE)
    assert match.group(0) != "VUMQDmuITOEHzhviLE5V0VG9cPMQkyxd"
