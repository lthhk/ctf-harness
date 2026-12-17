"""A background job the model walks away from is wasted work.

The job's output is the answer and the run's wall clock is running, so until the
job has been read to a terminal state the only useful actions are polling it,
submitting, or ending.
"""
from __future__ import annotations

from ctf_harness.core.orchestrator import (
    _JOB_GATE_REFUSALS, _JOB_GATE_TOOLS, _job_gate_allows,
)
from ctf_harness.models.tool import ToolCall


def _call(tool: str, **arguments) -> ToolCall:
    return ToolCall(tool_name=tool, arguments=arguments)


def test_polling_and_finishing_stay_available():
    for tool in ("sandbox.job_status", "sandbox.job_output", "sandbox.job_kill",
                 "candidate.submit", "finish", "notes.pin"):
        assert tool in _JOB_GATE_TOOLS


def test_starting_other_work_is_refused_while_a_job_is_pending():
    for tool in ("workspace.write", "sandbox.exec", "web.upload", "binary.info"):
        assert tool not in _JOB_GATE_TOOLS
        assert not _job_gate_allows(_call(tool))


def test_a_write_through_the_web_is_still_refused():
    assert not _job_gate_allows(_call("web.request", url="http://target/", method="POST"))


def test_read_only_recon_may_run_while_a_job_is_pending():
    # Looking something up while a scan runs costs one round-trip and keeps the
    # model from spending it on a poll that brings no new bytes.
    for tool in ("knowledge.lookup", "target.profile", "sandbox.probe", "skill.read"):
        assert _job_gate_allows(_call(tool))
    assert _job_gate_allows(_call("web.request", url="http://target/", method="GET"))


def test_the_gate_is_bounded():
    assert 3 <= _JOB_GATE_REFUSALS <= 30
