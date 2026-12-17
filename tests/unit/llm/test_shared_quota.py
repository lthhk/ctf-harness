"""W8 shared quota: one account, many processes.

Covers the plan's regression cases T26, T27 and T28:
  * two processes compete for the last quota slot and only the fitting one goes out;
  * a rate limit in one run puts the other runs on the same cooldown;
  * cancelling while queued sends no request, and a queued request is not an attempt;
  * an interrupted dispatch keeps the unknown fact instead of pretending it was never sent.
"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from ctf_harness.llm.base import ModelOrigin
from ctf_harness.llm.quota import QuotaScopeConfig, SharedQuota, account_alias, scope_key


@pytest.fixture
def quota(tmp_path):
    db = tmp_path / "quota.sqlite3"
    coordinator = SharedQuota(db_path=db, scope="test-scope",
                               config=QuotaScopeConfig(rpm=2, tpm=None, max_concurrency=1))
    yield coordinator
    coordinator.close()


@pytest.mark.p1
def test_the_scope_key_never_contains_the_key():
    key = scope_key("https://api.example.com/v1", "super-secret-key")
    assert "super-secret-key" not in key
    assert account_alias("super-secret-key") in key
    assert key == scope_key("https://api.example.com/v1", "super-secret-key")
    assert key != scope_key("https://api.example.com/v1", "another-key")


@pytest.mark.p1
def test_a_second_process_sees_the_same_cooldown(tmp_path):
    """T26: the scope lives in one file, so a cooldown is shared."""
    db = tmp_path / "quota.sqlite3"
    first = SharedQuota(db_path=db, scope="shared", config=QuotaScopeConfig())
    second = SharedQuota(db_path=db, scope="shared", config=QuotaScopeConfig())
    try:
        first.note_rate_limited(30.0)
        assert second.cooldown_remaining() > 20
    finally:
        first.close()
        second.close()


@pytest.mark.p1
def test_cancelling_while_queued_sends_no_request(quota):
    """T27: a cancelled wait never dispatches."""
    calls = {"n": 0}

    def cancelled() -> bool:
        calls["n"] += 1
        return True

    lease = quota.wait_for_capacity(request_id="req-cancel", run_id="R1",
                                    estimated_tokens=100, timeout_s=1, cancelled=cancelled)
    assert lease is None
    snapshot = quota.snapshot()
    assert snapshot["window_count"] == 0
    assert snapshot["concurrency"] == 0


@pytest.mark.p1
def test_concurrency_limits_the_number_of_open_requests(quota):
    """T26: only one request may be in flight for this scope."""
    first = quota.wait_for_capacity(request_id="req-1", run_id="R1",
                                    estimated_tokens=100, timeout_s=1)
    assert first is not None
    second = quota.wait_for_capacity(request_id="req-2", run_id="R2",
                                     estimated_tokens=100, timeout_s=0.5)
    assert second is None, "the second request must wait for the first to settle"
    quota.settle(first)
    third = quota.wait_for_capacity(request_id="req-3", run_id="R3",
                                    estimated_tokens=100, timeout_s=1)
    assert third is not None


@pytest.mark.p1
def test_a_rate_limit_becomes_a_shared_cooldown(quota):
    quota.note_rate_limited(20.0)
    assert quota.cooldown_remaining() > 15
    lease = quota.wait_for_capacity(request_id="req-cool", run_id="R1",
                                    estimated_tokens=100, timeout_s=0.5)
    assert lease is None, "a cooling scope must not dispatch"


@pytest.mark.p1
def test_settling_twice_frees_the_slot_only_once(quota):
    lease = quota.wait_for_capacity(request_id="req-settle", run_id="R1",
                                    estimated_tokens=100, timeout_s=1)
    assert lease is not None
    quota.settle(lease, reported_tokens=120)
    quota.settle(lease, reported_tokens=120)
    assert quota.snapshot()["concurrency"] == 0


@pytest.mark.p1
def test_two_processes_compete_for_the_last_slot(tmp_path):
    """T26: the reservation is decided in the shared file, not in memory."""
    db = tmp_path / "quota.sqlite3"
    coordinator = SharedQuota(db_path=db, scope="race",
                              config=QuotaScopeConfig(rpm=None, tpm=None, max_concurrency=1))
    lease = coordinator.wait_for_capacity(request_id="req-main", run_id="R-main",
                                         estimated_tokens=100, timeout_s=1)
    assert lease is not None

    script = textwrap.dedent(
        f"""
        import sys
        sys.path.insert(0, {str(Path(__file__).parent.parent.parent / 'src')!r})
        from ctf_harness.llm.quota import SharedQuota, QuotaScopeConfig
        q = SharedQuota(db_path={str(db)!r}, scope="race",
                        config=QuotaScopeConfig(max_concurrency=1))
        lease = q.wait_for_capacity(request_id="req-other", run_id="R-other",
                                    estimated_tokens=100, timeout_s=1)
        print("GRANTED" if lease else "WAITED")
        q.close()
        """
    )
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60)
    assert "WAITED" in result.stdout, result.stdout + result.stderr
    coordinator.close()


@pytest.mark.p1
def test_an_unsettled_request_keeps_its_unknown_fact(quota):
    """T28: a dispatched request that never settles stays visible."""
    lease = quota.wait_for_capacity(request_id="req-lost", run_id="R1",
                                    estimated_tokens=100, timeout_s=1)
    assert lease is not None
    # The process died before settling: the slot stays taken until the lease expires.
    assert quota.snapshot()["concurrency"] == 1
    snapshot = quota.snapshot()
    assert snapshot["window_count"] == 1, "the window keeps the request that went out"


@pytest.mark.p1
def test_a_rate_limit_in_one_run_pauses_the_other_runs(tmp_path):
    """T26: the cooldown is shared, not private to the run that hit the limit."""
    import httpx
    import openai

    from ctf_harness.llm.gateway import Gateway

    db = tmp_path / "quota.sqlite3"
    coordinator = SharedQuota(db_path=db, scope="shared-429",
                              config=QuotaScopeConfig(rpm=None, tpm=None, max_concurrency=1,
                                                     cooldown_s=30.0))
    request = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
    response = httpx.Response(429, request=request, json={"error": {"message": "rate limited"}})

    class Failing:
        origin = __import__("ctf_harness.llm.base", fromlist=["ModelOrigin"]).ModelOrigin.REAL_MODEL
        backend_name = "failing"

        def generate(self, messages, tools, model_config):
            # The adapter reports a provider limit as a retryable BackendError.
            from ctf_harness.llm.base import BackendError
            raise BackendError("rate_limited", True, "rate limited")

    # No retry: the point is the shared cooldown the first limit leaves behind.
    gateway = Gateway(Failing(), {}, retries=0, retry_delay=0)
    gateway.set_quota(coordinator, "R-1")
    with pytest.raises(Exception):
        gateway.generate([{"role": "user", "content": "hi"}], [], {"max_output_tokens": 64})
    # The other run of the same account now waits.
    assert coordinator.cooldown_remaining() > 0
    other = SharedQuota(db_path=db, scope="shared-429",
                        config=QuotaScopeConfig(rpm=None, tpm=None, max_concurrency=1,
                                               cooldown_s=30.0))
    try:
        lease = other.wait_for_capacity(request_id="req-other", run_id="R-2",
                                        estimated_tokens=10, timeout_s=0.5)
        assert lease is None, "a cooling scope must not dispatch another run"
    finally:
        other.close()
        coordinator.close()


@pytest.mark.p1
def test_a_rate_limit_followed_by_a_success_is_two_attempts_one_turn(tmp_path):
    """T29: the network retry is another request inside the same generation."""
    from ctf_harness.llm.base import BackendError, LLMResponse
    from ctf_harness.llm.gateway import Gateway

    class Flaky:
        origin = ModelOrigin.REAL_MODEL
        backend_name = "flaky"

        def __init__(self):
            self.calls = 0

        def generate(self, messages, tools, model_config):
            self.calls += 1
            if self.calls == 1:
                raise BackendError("rate_limited", True, "rate limited")
            return LLMResponse(text="ok", input_tokens=100, output_tokens=10,
                              usage_source="reported", finish_reason="stop",
                              request_id="req-2")

    client = Flaky()
    gateway = Gateway(client, {}, retries=2, retry_delay=0)
    response = gateway.generate([{"role": "user", "content": "hi"}], [], {"max_output_tokens": 64},
                                turn_id="T-001", purpose="action")
    assert response.text == "ok"
    assert client.calls == 2, "the retry is a second request"
    # Two attempts, one of them failed; both belong to the same turn and generation.
    assert len(gateway.calls) == 2
    assert {call.turn_id for call in gateway.calls} == {"T-001"}
    assert [call.error_code for call in gateway.calls] == ["rate_limited", None]


@pytest.mark.p1
def test_an_interrupted_dispatch_keeps_its_fact_and_frees_the_slot(tmp_path):
    """T28: the slot is reclaimed after the lease expires, but the request stays visible."""
    db = tmp_path / "quota.sqlite3"
    coordinator = SharedQuota(db_path=db, scope="crash",
                              config=QuotaScopeConfig(rpm=None, tpm=None, max_concurrency=1))
    lease = coordinator.wait_for_capacity(request_id="req-crash", run_id="R-1",
                                         estimated_tokens=100, timeout_s=1)
    assert lease is not None
    # The process dies: the request went out, but nobody settled it.
    coordinator._conn.execute(
        "UPDATE request_reservations SET lease_expires_at=? WHERE request_id=?",
        (0.0, "req-crash"))
    coordinator._conn.commit()

    other = SharedQuota(db_path=db, scope="crash",
                        config=QuotaScopeConfig(rpm=None, tpm=None, max_concurrency=1))
    try:
        # The next request reclaims the expired slot and may use it.
        lease = other.wait_for_capacity(request_id="req-next", run_id="R-2",
                                        estimated_tokens=100, timeout_s=2)
        assert lease is not None, "the expired slot must be reclaimed"
        # The request that went out is still recorded as expired, not as never sent.
        rows = other._conn.execute(
            "SELECT status FROM request_reservations WHERE request_id=?", ("req-crash",)).fetchall()
        assert rows and rows[0][0] == "expired", "the fact of the dispatch is kept"
    finally:
        other.close()
        coordinator.close()
