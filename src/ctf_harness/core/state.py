"""Run state machine: single controller, legal transitions only (design doc §4.4).

Terminal states are never overwritten; a rerun is a new run_id.
"""
from __future__ import annotations

from datetime import datetime

from ..models.run import RunState, RunStatus


class InvalidTransition(ValueError):
    pass


_ABNORMAL = {RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.INTERRUPTED}
_STOPS = {RunStatus.EXHAUSTED, RunStatus.STOPPED}

_ALLOWED: dict[RunStatus, set[RunStatus]] = {
    RunStatus.CREATED: {RunStatus.PREPARING, *_ABNORMAL},
    RunStatus.PREPARING: {RunStatus.RECON, RunStatus.SOLVING, *_ABNORMAL},
    RunStatus.RECON: {RunStatus.SOLVING, *_ABNORMAL},
    RunStatus.SOLVING: {
        RunStatus.VERIFYING, *_STOPS, *_ABNORMAL,
    },
    RunStatus.VERIFYING: {
        RunStatus.SOLVING, RunStatus.SUCCEEDED, *_STOPS, *_ABNORMAL,
    },
}

TERMINAL = {
    RunStatus.SUCCEEDED, RunStatus.EXHAUSTED,
    RunStatus.STOPPED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.INTERRUPTED,
}


def can_transition(current: RunStatus, new: RunStatus) -> bool:
    return new in _ALLOWED.get(current, set())


def transition(state: RunState, new: RunStatus, reason: str | None = None) -> RunState:
    if not can_transition(state.status, new):
        raise InvalidTransition(f"{state.status.value} -> {new.value} is not allowed")
    state.status = new
    state.updated_at = datetime.now().astimezone()
    if reason and new in TERMINAL:
        state.failure_reason = reason
    return state


def is_terminal(state: RunState) -> bool:
    return state.status in TERMINAL
