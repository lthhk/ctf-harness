"""Waiting out a provider limit is not the agent's work.

A 429 cooldown is a property of the account, not of the run. Charging it to the
run's wall clock kills a run that was about to finish, and debiting the input
estimate for a request the provider refused before it ran invents spend that
never happened.
"""
from __future__ import annotations

import time

from ctf_harness.core.admission import AdmissionController
from ctf_harness.core.budget import Budget
from ctf_harness.models.run import BudgetState, RunState


def _budget(wall_limit: int = 100) -> Budget:
    state = RunState(run_id="R-test", budget=BudgetState(wall_time_limit_seconds=wall_limit))
    return Budget.from_profile(state, {"max_tokens": 1000}, wall_limit=wall_limit)


def test_a_rate_limit_cooldown_does_not_consume_the_wall_clock():
    budget = _budget(wall_limit=1)
    time.sleep(0.05)
    assert budget.elapsed_seconds() > 0
    budget.note_external_wait(10_000.0)
    assert budget.elapsed_seconds() < 1.0
    assert budget.exhausted_reason() is None
    assert budget.remaining_seconds() > 0


def test_the_wall_clock_still_bounds_the_agents_own_work():
    budget = _budget(wall_limit=1)
    budget.note_external_wait(0.0)
    time.sleep(1.05)
    assert budget.exhausted_reason() == "wall_time_exhausted"


def test_the_admission_deadline_moves_with_the_cooldown():
    admission = AdmissionController(context_window=32768, run_token_limit=100_000,
                                   wall_deadline=time.monotonic() - 1)
    denied = admission.admit(estimated_input=100, output_limit=64)
    assert denied.allowed is False and denied.reason == "deadline_expired"
    admission.note_external_wait(600.0)
    assert admission.admit(estimated_input=100, output_limit=64).allowed is True


def test_a_refused_request_is_not_debited():
    admission = AdmissionController(context_window=32768, run_token_limit=100_000)
    decision = admission.admit(estimated_input=9000, output_limit=512, request_id="req-1")
    assert decision.allowed and decision.reserved == 9512
    admission.settle("req-1", None, decision.estimated_input, executed=False)
    assert admission.estimated_unknown_debit == 0
    assert admission.reserved_inflight == 0
    # An executed request that reported no usage is still an unknown debit.
    decision = admission.admit(estimated_input=9000, output_limit=512, request_id="req-2")
    admission.settle("req-2", None, decision.estimated_input)
    assert admission.estimated_unknown_debit == 9000
