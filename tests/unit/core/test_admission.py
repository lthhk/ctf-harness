"""W7 request admission: budget, context window, deadline and settlement.

Covers the plan's regression cases T22, T23, T24 and T25:
  * a request that does not fit the remaining budget is not sent at all;
  * unknown usage is settled conservatively and never counted as zero;
  * settling the same request twice counts once;
  * action, repair and summary requests all pass through the same entry point.
"""
from __future__ import annotations

import pytest

from ctf_harness.core.admission import AdmissionController, estimate_messages
from ctf_harness.llm.base import LLMResponse
from ctf_harness.llm.gateway import Gateway


@pytest.mark.p1
def test_a_request_that_does_not_fit_the_budget_is_not_sent():
    """T22: the historical counter-example must be refused, not truncated."""
    controller = AdmissionController(context_window=32768, run_token_limit=200000)
    controller.reported_tokens = 200000 - 1664  # only 1664 tokens are left
    decision = controller.admit(estimated_input=15299, output_limit=2048)
    assert not decision.allowed
    assert decision.reason == "run_budget_exceeded"
    assert controller.reserved_inflight == 0


@pytest.mark.p1
def test_the_output_limit_is_shrunk_before_the_request_is_refused():
    controller = AdmissionController(context_window=32768, run_token_limit=200000)
    controller.reported_tokens = 200000 - 3000
    decision = controller.admit(estimated_input=1000, output_limit=2048)
    assert decision.allowed
    assert decision.output_limit < 2048
    assert decision.output_limit >= controller.min_output_tokens


@pytest.mark.p1
def test_a_request_larger_than_the_context_window_is_refused():
    controller = AdmissionController(context_window=4096, run_token_limit=200000)
    decision = controller.admit(estimated_input=8000, output_limit=2048)
    assert not decision.allowed
    assert decision.reason == "context_window_exceeded"


@pytest.mark.p1
def test_unknown_usage_is_settled_conservatively():
    """T23: an unknown bill is an estimate, never zero."""
    controller = AdmissionController(context_window=32768, run_token_limit=200000)
    controller.reserve("req-1", 1000)
    assert controller.reserved_inflight == 1000
    controller.settle("req-1", None, 1200)
    assert controller.reserved_inflight == 0
    assert controller.estimated_unknown_debit == 1200
    assert controller.reported_tokens == 0


@pytest.mark.p1
def test_settling_the_same_request_twice_counts_once():
    """T24: settlement is idempotent per request id."""
    controller = AdmissionController(context_window=32768, run_token_limit=200000)
    controller.reserve("req-1", 1000)
    controller.settle("req-1", 900, 0)
    controller.settle("req-1", 900, 0)
    assert controller.reported_tokens == 900
    assert controller.reserved_inflight == 0


@pytest.mark.p1
def test_a_deadline_in_the_past_stops_the_request():
    controller = AdmissionController(context_window=32768, run_token_limit=200000,
                                     wall_deadline=0.0)
    decision = controller.admit(estimated_input=100, output_limit=512)
    assert not decision.allowed
    assert decision.reason == "deadline_expired"


class _Client:
    def __init__(self):
        self.calls = 0

    def generate(self, messages, tools, model_config):
        self.calls += 1
        return LLMResponse(text="ok", input_tokens=100, output_tokens=10,
                           usage_source="reported", finish_reason="stop")


@pytest.mark.p1
def test_every_request_kind_passes_the_same_admission_point():
    """T25: action, repair and summary all go through the gateway."""
    client = _Client()
    gateway = Gateway(client, {}, retry_delay=0)
    controller = AdmissionController(context_window=32768, run_token_limit=100000)
    gateway.set_admission(controller)
    gateway.generate([{"role": "user", "content": "hello"}], [], {"max_output_tokens": 256},
                     purpose="action")
    gateway.generate([{"role": "user", "content": "hello"}], [], {"max_output_tokens": 256},
                     purpose="repair")
    gateway.generate([{"role": "user", "content": "hello"}], [], {"max_output_tokens": 256},
                     purpose="compaction")
    assert client.calls == 3
    assert controller.reported_tokens == 3 * 110


@pytest.mark.p1
def test_the_estimate_is_a_control_number_not_a_bill():
    """The estimate never appears as reported usage."""
    controller = AdmissionController(context_window=32768, run_token_limit=200000)
    decision = controller.admit(estimated_input=estimate_messages(
        [{"role": "user", "content": "hello world"}]), output_limit=128,
        request_id="req-estimate")
    assert decision.allowed
    assert controller.reported_tokens == 0
    assert controller.estimated_unknown_debit == 0
    assert controller.reserved_inflight > 0
