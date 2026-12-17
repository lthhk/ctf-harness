"""The shared quota lease must be released on every exit path.

A lease that is not settled holds the account's concurrency slot until it
expires (15 minutes). The next run of the same account then waits for a slot
that is not coming and dies with a misleading error.
"""
from __future__ import annotations

import threading
import time

import pytest

from ctf_harness.core.admission import AdmissionController
from ctf_harness.llm.base import LLMClient, LLMResponse
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.quota import QuotaScopeConfig, SharedQuota


class RefusingClient(LLMClient):
    """A client that always fails, so the request path is left early."""

    def generate(self, messages, tools, cfg):  # noqa: ANN001, ANN201
        raise RuntimeError("the backend refused the request")


class CountingClient(LLMClient):
    def __init__(self) -> None:
        self.calls = 0

    def generate(self, messages, tools, cfg):  # noqa: ANN001, ANN201
        self.calls += 1
        return LLMResponse(text="ok", tool_calls=[], request_id="req-1",
                           input_tokens=10, output_tokens=5, usage_source="reported",
                           finish_reason="stop")


@pytest.fixture()
def quota(tmp_path):
    coordinator = SharedQuota(db_path=tmp_path / "quota.sqlite3", scope="test",
                              config=QuotaScopeConfig(rpm=1000, tpm=10_000_000,
                                                      max_concurrency=1, cooldown_s=1.0))
    yield coordinator
    coordinator.close()


def test_a_refused_request_releases_its_lease(quota):
    """A request the admission controller refuses must not hold the slot."""
    gateway = Gateway(RefusingClient(), {"base_url_env": "LLM_BASE_URL",
                                         "api_key_env": "LLM_API_KEY"}, retry_delay=0)
    gateway.set_quota(quota, run_id="R-1")
    admission = AdmissionController(context_window=100_000, run_token_limit=1)
    gateway.set_admission(admission)

    with pytest.raises(Exception):
        gateway.generate([{"role": "user", "content": "hi"}], [])

    # The slot is free again: the next request is not blocked.
    assert quota.snapshot()["concurrency"] == 0


def test_a_successful_request_releases_its_lease(quota):
    gateway = Gateway(CountingClient(), {"base_url_env": "LLM_BASE_URL",
                                        "api_key_env": "LLM_API_KEY"}, retry_delay=0)
    gateway.set_quota(quota, run_id="R-2")
    response = gateway.generate([{"role": "user", "content": "hi"}], [])
    assert response.text == "ok"
    assert quota.snapshot()["concurrency"] == 0


def test_a_run_that_dies_mid_request_does_not_block_the_next_run(quota):
    """The regression: a killed run must not stall the whole account."""
    gateway = Gateway(RefusingClient(), {"base_url_env": "LLM_BASE_URL",
                                         "api_key_env": "LLM_API_KEY"}, retry_delay=0)
    gateway.set_quota(quota, run_id="R-3")
    admission = AdmissionController(context_window=100_000, run_token_limit=1)
    gateway.set_admission(admission)
    with pytest.raises(Exception):
        gateway.generate([{"role": "user", "content": "hi"}], [])

    # Another process of the same account gets its slot immediately.
    second = Gateway(CountingClient(), {"base_url_env": "LLM_BASE_URL",
                                        "api_key_env": "LLM_API_KEY"}, retry_delay=0)
    second.set_quota(quota, run_id="R-4")
    started = time.monotonic()
    response = second.generate([{"role": "user", "content": "hi"}], [])
    assert time.monotonic() - started < 5.0
    assert response.text == "ok"


def test_the_wait_timeout_is_not_reported_as_a_cancellation(quota):
    """A busy account and a cancelled run are different facts."""
    busy = SharedQuota(db_path=quota.db_path, scope="test",
                       config=QuotaScopeConfig(rpm=1000, tpm=10_000_000,
                                               max_concurrency=1, cooldown_s=1.0))
    try:
        # Hold the only slot.
        lease = busy.wait_for_capacity(request_id="holder", run_id="R-0",
                                       estimated_tokens=10)
        assert lease is not None
        gateway = Gateway(CountingClient(), {"base_url_env": "LLM_BASE_URL",
                                             "api_key_env": "LLM_API_KEY"}, retry_delay=0)
        gateway.set_quota(busy, run_id="R-5")
        gateway.quota_wait_timeout_s = 2.0
        with pytest.raises(Exception) as info:
            gateway.generate([{"role": "user", "content": "hi"}], [])
        assert "cancelled" not in str(info.value).lower()
    finally:
        busy.close()


def test_a_cancelled_run_is_reported_as_cancelled(quota):
    gateway = Gateway(CountingClient(), {"base_url_env": "LLM_BASE_URL",
                                        "api_key_env": "LLM_API_KEY"}, retry_delay=0)
    gateway.set_quota(quota, run_id="R-6")
    gateway.cancel_check = lambda: True
    with pytest.raises(Exception) as info:
        gateway.generate([{"role": "user", "content": "hi"}], [])
    assert "cancelled" in str(info.value).lower()
