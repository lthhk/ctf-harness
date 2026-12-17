"""An exhausted provider account is neither a harness fault nor a task failure.

The provider answers 402 when the account has no balance left. The run must
say so with its own stop code, so the failure attribution does not blame the
harness (infrastructure error) and does not blame the task either.
"""
from __future__ import annotations

import pytest

from ctf_harness.evaluation.metrics import classify_failure
from ctf_harness.llm.openai_adapter import classify_openai_error
from ctf_harness.models.run import StopCode


class FakeStatusError(Exception):
    """An SDK error that only carries a status code."""

    def __init__(self, status: int, message: str = "") -> None:
        super().__init__(message or f"Error code: {status}")
        self.status_code = status


def test_a_payment_required_is_a_quota_exhaustion():
    code, retryable = classify_openai_error(FakeStatusError(402))
    assert code == "quota_exhausted"
    assert retryable is False, "no balance will not come back by retrying"


def test_an_insufficient_balance_message_is_a_quota_exhaustion():
    code, retryable = classify_openai_error(
        FakeStatusError(400, "Sorry, your account balance is insufficient"))
    assert code == "quota_exhausted"
    assert retryable is False


def test_a_rate_limit_is_still_retryable():
    import openai

    error = openai.RateLimitError.__new__(openai.RateLimitError)
    Exception.__init__(error, "rate limit reached")
    code, retryable = classify_openai_error(error)
    assert code == "rate_limited"
    assert retryable is True


def test_the_stop_code_keeps_it_apart_from_an_infrastructure_fault():
    assert StopCode.PROVIDER_QUOTA_EXHAUSTED.value == "provider_quota_exhausted"
    assert classify_failure("FAILED", "NOT_CHECKED", "provider_quota_exhausted") \
        == "provider_quota_exhausted"
    assert classify_failure("FAILED", "NOT_CHECKED", "runtime_error") \
        == "infrastructure_error"
