"""A backend that hangs on one request must not end the run.

The failure this pins down: the provider stopped answering.  The gateway
retried, the retry timed out too, and the exception went straight out of the
main loop.  The run ended FAILED / runtime_error and every step it had spent
was thrown away with it - three of thirteen XBOW runs died that way, one of
them after 75 tool calls and 1.1M tokens of real work.

A hung request says nothing about the level, so the run keeps the steps it
already spent and tries the turn again.
"""
from __future__ import annotations

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.orchestrator import MAX_TRANSIENT_ERROR_RETRIES, Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.run import StopCode

FLAG = "flag{202411041337}"


class _HungThenWorking:
    """The backend stops answering for a while, then comes back."""

    origin = MockLLMClient.origin
    backend_name = "scripted"

    def __init__(self, hangs: int):
        self.hangs = hangs
        self.calls = 0
        self.inner = MockLLMClient()
        self.inner.set_actions([
            {"kind": "tool_call", "tool_name": "candidate.submit",
             "arguments": {"candidate": FLAG}},
        ])

    def generate(self, messages, tools, model_config):
        self.calls += 1
        if self.calls <= self.hangs:
            raise TimeoutError("the request timed out")
        return self.inner.generate(messages, tools, model_config)


def _solve(client):
    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    gateway = Gateway(client, {}, retry_delay=0, retries=0)
    return Orchestrator(settings=Settings.load()).solve(
        loaded, gateway, mock=True, max_steps=8)


def test_a_hung_request_does_not_end_the_run():
    """One request that never came back: the run tries the turn again."""
    client = _HungThenWorking(hangs=1)
    result = _solve(client)

    assert client.calls == 2, "the turn was not retried after the hung request"
    assert result.state.stop_code != StopCode.RUNTIME_ERROR, (
        "a hung request was filed as a harness fault")
    assert result.state.status.value in ("SUCCEEDED", "STOPPED", "EXHAUSTED")


def test_the_recovery_budget_is_bounded():
    """A backend that never answers must not spin for ever."""
    client = _HungThenWorking(hangs=10_000)
    result = _solve(client)

    assert client.calls == MAX_TRANSIENT_ERROR_RETRIES + 1, (
        "the recovery attempts are not bounded")
    assert result.state.status.value in ("FAILED", "EXHAUSTED")
