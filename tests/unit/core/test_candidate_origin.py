"""A delivery the model got wrong must not end the run.

Two defects showed up in the same real run: the model's `finish` carried a
mangled value (the flag without its closing brace), and the run was closed as
"completed unverified" even though the delivery had been *rejected*. The
candidate the model had already submitted correctly was buried by it.

A second one: a candidate that overlaps the model's own previous submission
is not the target echoing a value back, so it is not "reflected input".
"""
from __future__ import annotations

import json

from ctf_harness.config import Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.models.agent import Attempt
from ctf_harness.models.tool import ToolCall
from ctf_harness.tools.artifact import ArtifactStore


def _orchestrator() -> Orchestrator:
    return Orchestrator(settings=Settings.load())


def _classify(page: str, candidate: str, previous_action: dict, tmp_path):
    artifacts = ArtifactStore(tmp_path / "run", "R-test")
    uri, _ = artifacts.put(page.encode("utf-8"), "network_exchange", "GET /")
    attempt = Attempt(attempt_id="A-001", action=previous_action,
                      observation_summary="page", artifact_refs=[uri])
    orchestrator = _orchestrator()
    env = {"artifacts": artifacts, "attempts": [attempt]}
    record = ToolCall(tool_name="candidate.submit", arguments={"candidate": candidate})
    origin, _refs, _derivation, _notes = orchestrator._classify_candidate(env, candidate, record)
    return origin


def test_a_resubmitted_value_is_not_a_reflected_input(tmp_path):
    """The model submitting its own value again says nothing about its origin."""
    page = "<html><body>The current flag is: FLAG{abc123}</body></html>"
    previous = {"tool": "candidate.submit", "arguments": {"candidate": "FLAG{abc123}"}}
    origin = _classify(page, "FLAG{abc123}", previous, tmp_path)
    assert origin == "target_observed"


def test_a_value_the_target_echoed_is_still_a_reflected_input(tmp_path):
    """A value that came back from a request we sent is an echo."""
    page = "<html><body>you sent FLAG{abc123}</body></html>"
    previous = {"tool": "web.request", "arguments": {"url": "http://target/?q=FLAG{abc123}"}}
    origin = _classify(page, "FLAG{abc123}", previous, tmp_path)
    assert origin == "reflected_input"
