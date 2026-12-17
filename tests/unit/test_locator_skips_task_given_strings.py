"""What the task handed the model cannot be the answer.

The access credential is in the task description, and the target's own page
echoes it back in a script tag.  A locator that does not know this reports
the credential as the deliverable and tells the agent to submit it.
"""
from __future__ import annotations

from ctf_harness.core.orchestrator import _ARTIFACT_REF_RE
import re

DESCRIPTION = ("取得 natas11 的口令并原样输出\n"
               "Access: HTTP Basic, 用户名 natas10, 口令 EgjlkzB6E8LJyf2Obt4q7q4ewt5ZWSNv")
SUMMARY = ('inline_script: var wechallinfo = { "level": "natas10", '
           '"pass": "EgjlkzB6E8LJyf2Obt4q7q4ewt5ZWSNv" };')


def test_the_credential_in_the_description_is_not_a_candidate():
    haystack = _ARTIFACT_REF_RE.sub(" ", SUMMARY)
    match = re.search(r"[A-Za-z0-9]{24,64}", haystack, re.MULTILINE)
    assert match.group(0) in DESCRIPTION
