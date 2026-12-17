"""Budget ledger: real counts of model requests, tool calls, tokens and time (§4.5).

Max steps and the tool-call cap are separate limits. Tokens are recorded as
reported, estimated or unknown; unknown is never folded into zero. Time uses a
monotonic clock so wall-clock changes cannot distort a run.
"""
from __future__ import annotations

import time

from ..llm.base import ModelCallRecord
from ..models.run import BudgetState, RunState, StopCode


class Budget:
    def __init__(
        self,
        state: RunState,
        max_steps: int | None = None,
        max_flag_rejections: int = 3,
        no_progress_feedback_after: int = 5,
        max_format_rejections: int = 6,
    ):
        self.state = state
        self.max_steps = max_steps
        self.max_flag_rejections = max_flag_rejections
        self.no_progress_feedback_after = no_progress_feedback_after
        # A malformed candidate is a model mistake, not a wrong answer: it gets
        # its own, larger budget so that a confused agent is not cut off after
        # three sloppy submissions.
        self.max_format_rejections = max_format_rejections
        self._start = time.monotonic()
        # Time the run spent blocked on an external limit (provider 429 cooldown,
        # shared-quota slot). It is not the agent's own work, so it must not eat
        # the wall-clock budget that exists to bound that work.
        self._external_wait = 0.0
        self.external_wait_capped = False
        self.steps = 0
        self.model_requests = 0
        self.model_turns = 0
        self.repair_requests = 0
        self.tool_calls = 0
        self.reported_tokens = 0
        self.estimated_tokens = 0
        self.unknown_usage_calls = 0
        self.calls: list[ModelCallRecord] = []

    @classmethod
    def from_profile(cls, state: RunState, profile: dict, wall_limit: int | None = None) -> "Budget":
        b = state.budget
        b.tokens_limit = int(profile.get("max_tokens", b.tokens_limit))
        b.tool_calls_limit = int(profile.get("max_tool_calls", b.tool_calls_limit))
        if wall_limit is not None:
            b.wall_time_limit_seconds = wall_limit
        return cls(
            state,
            max_steps=int(profile.get("max_steps", b.tool_calls_limit)),
            max_flag_rejections=int(profile.get("max_flag_rejections", 3)),
            no_progress_feedback_after=int(profile.get(
                "no_progress_feedback_after", profile.get("max_no_progress", 5))),
            max_format_rejections=int(profile.get("max_format_rejections", 6)),
        )

    # --- time ---
    def elapsed_seconds(self) -> float:
        return max(0.0, time.monotonic() - self._start - self._external_wait)

    def note_external_wait(self, seconds: float) -> None:
        """Record time blocked on a provider limit; it is excluded from the wall clock.

        The exclusion is capped at the wall limit itself: a provider that keeps
        answering 429 must not be able to keep a run alive for ever, so at most
        the budget can be doubled by waiting.
        """
        cap = float(self.state.budget.wall_time_limit_seconds)
        self._external_wait += max(0.0, float(seconds))
        if self._external_wait >= cap:
            self._external_wait = cap
            self.external_wait_capped = True

    @property
    def external_wait_seconds(self) -> float:
        return self._external_wait

    def remaining_seconds(self) -> float:
        return max(0.0, self.state.budget.wall_time_limit_seconds - self.elapsed_seconds())

    # --- limits ---
    def exhausted_reason(self) -> str | None:
        b = self.state.budget
        if self.elapsed_seconds() >= b.wall_time_limit_seconds:
            return "wall_time_exhausted"
        if b.tokens_used >= b.tokens_limit:
            return "token_budget_exhausted"
        if b.tool_calls_used >= b.tool_calls_limit:
            return "tool_call_limit_exhausted"
        if b.flag_rejections >= self.max_flag_rejections:
            return "flag_rejection_limit"
        if self.max_steps is not None and self.steps >= self.max_steps:
            return "max_steps_reached"
        return None

    def stop_code(self) -> StopCode | None:
        """Why the loop must stop now; None while the run may continue."""
        reason = self.exhausted_reason()
        return StopCode(reason) if reason else None

    def ok(self) -> bool:
        return self.exhausted_reason() is None

    def can_spend_tool_call(self) -> bool:
        return self.state.budget.tool_calls_used < self.state.budget.tool_calls_limit and self.ok()

    # --- accounting ---
    def note_turn(self) -> None:
        self.steps += 1
        self.model_turns += 1
        self.state.budget.model_turns = self.model_turns

    def note_tool_call(self) -> None:
        self.tool_calls += 1
        self.state.budget.tool_calls_used += 1

    def note_model_call(self, record: ModelCallRecord) -> None:
        self.model_requests += 1
        self.calls.append(record)
        if record.purpose == "repair":
            self.repair_requests += 1
        if record.input_tokens is None or record.output_tokens is None:
            self.unknown_usage_calls += 1
        known = (record.input_tokens or 0) + (record.output_tokens or 0)
        if record.usage_source == "reported":
            self.reported_tokens += known
        elif known:
            self.estimated_tokens += known
        self._sync()

    def remaining_tokens(self) -> int:
        return max(0, self.state.budget.tokens_limit - self.state.budget.tokens_used)

    def last_reported_input_tokens(self) -> int | None:
        """Server-reported input size of the most recent request, when the backend reported one."""
        for record in reversed(self.calls):
            if record.ok and record.usage_source == "reported" and record.purpose == "action":
                return record.input_tokens
            if record.purpose == "action":
                return None
        return None

    def note_tokens(self, count: int) -> None:
        """Legacy entry for callers that only know a flat estimate."""
        self.estimated_tokens += max(0, count)
        self._sync()

    def note_flag_rejection(self) -> None:
        self.state.budget.flag_rejections += 1

    def note_format_rejection(self) -> None:
        """Shape failures are counted apart from independent-verification refusals."""
        self.state.budget.format_rejections += 1

    def _sync(self) -> None:
        b = self.state.budget
        b.tokens_used = self.reported_tokens + self.estimated_tokens
        b.model_requests = self.model_requests
        b.model_turns = self.model_turns
        b.repair_requests = self.repair_requests
        b.reported_tokens = self.reported_tokens
        b.estimated_tokens = self.estimated_tokens
        b.unknown_usage_calls = self.unknown_usage_calls

    def usage_summary(self) -> dict[str, int | None]:
        """Known totals plus how much is unknown, for reports and the UI."""
        return {
            "model_requests": self.model_requests,
            "model_turns": self.model_turns,
            "repair_requests": self.repair_requests,
            "tool_calls": self.tool_calls,
            "reported_tokens": self.reported_tokens,
            "estimated_tokens": self.estimated_tokens,
            "unknown_usage_calls": self.unknown_usage_calls,
            "input_tokens": sum(c.input_tokens for c in self.calls if c.input_tokens is not None),
            "output_tokens": sum(c.output_tokens for c in self.calls if c.output_tokens is not None),
            "elapsed_seconds": round(self.elapsed_seconds(), 3),
            "external_wait_seconds": round(self._external_wait, 3),
            "external_wait_capped": self.external_wait_capped,
        }

    # --- no-progress ---
    def note_no_progress(self, no_progress: bool) -> None:
        b = self.state.budget
        b.consecutive_no_progress = b.consecutive_no_progress + 1 if no_progress else 0

    def no_progress_triggered(self) -> bool:
        return self.state.budget.consecutive_no_progress >= self.no_progress_feedback_after
