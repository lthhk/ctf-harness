"""A value the run produced must not be refused as "made up".

A background job printed the delivery in its output; the model read the chunk
and submitted it. The harness only looked at artifacts, and that chunk had none
(the job output was never stored as one), so the correct candidate was refused
as invented - and the run died resubmitting it.
"""
from __future__ import annotations

from ctf_harness.core.orchestrator import Orchestrator

CANDIDATE = "slOKYGsjlJhaqKliGvrgWAzln0JyrWao"


class _Action:
    def __init__(self, arguments=None):
        self.tool_name = "sandbox.job_output"
        self.arguments = arguments or {}


def test_a_candidate_in_an_observation_summary_counts_as_seen():
    env = {
        "observations": [(_Action({"job_id": "JOB-001", "offset": 194}),
                          f"Password: {CANDIDATE}")],
        "attempts": [],
        "artifacts": None,
    }
    assert Orchestrator._seen_in_tool_output(env, CANDIDATE) is True


def test_a_candidate_nowhere_is_not_seen():
    env = {"observations": [(_Action(), "nothing here")], "attempts": [], "artifacts": None}
    assert Orchestrator._seen_in_tool_output(env, CANDIDATE) is False


def test_the_job_output_chunk_is_stored_as_an_artifact():
    """The chunk must be citable, so the harness can see what the model saw."""
    import inspect

    from ctf_harness.tools.executor import SandboxExecutor

    source = inspect.getsource(SandboxExecutor._job_output)
    assert 'self.artifacts.put(data, "tool_output"' in source
