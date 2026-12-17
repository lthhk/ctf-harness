"""One admission point for every model request.

Every request - action, repair, summary, network retry - passes through here.
Three facts are kept apart:

  * reported tokens: the backend told us what it used;
  * estimated unknown debit: a control estimate for calls whose usage is unknown;
  * reserved inflight: admitted but not settled yet.

The estimate is used for control only and never presented as a bill.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


def estimate_tokens(text: str) -> int:
    """A conservative token estimate when no tokenizer is available."""
    if not text:
        return 0
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    other = len(text) - ascii_chars
    return int(ascii_chars / 4) + int(other * 1.5) + 1


def estimate_messages(messages: list[dict[str, Any]]) -> int:
    total = 0
    for message in messages:
        total += estimate_tokens(str(message.get("content") or ""))
        for call in message.get("tool_calls") or []:
            function = call.get("function") or {}
            total += estimate_tokens(str(function.get("name") or ""))
            total += estimate_tokens(str(function.get("arguments") or ""))
    return total


def estimate_tools(tools: list[dict[str, Any]] | None) -> int:
    total = 0
    for tool in tools or []:
        total += estimate_tokens(str(tool.get("description") or ""))
        total += estimate_tokens(str(tool.get("parameters") or ""))
    return total


@dataclass
class AdmissionDecision:
    allowed: bool
    output_limit: int
    estimated_input: int
    reason: str = ""
    reserved: int = 0


@dataclass
class AdmissionController:
    """Decides whether a request may be dispatched, and how much it may cost."""

    context_window: int
    run_token_limit: int
    wall_deadline: float | None = None
    min_output_tokens: int = 64
    context_margin: int = 512
    budget_margin: int = 1024
    reported_tokens: int = 0
    estimated_unknown_debit: int = 0
    reserved_inflight: int = 0
    _reservations: dict[str, int] = field(default_factory=dict)
    _settled: set[str] = field(default_factory=set)

    # --- accounting ---
    def remaining_control(self) -> int:
        """Control budget left: reported + estimated unknown + reserved are taken off."""
        return max(0, self.run_token_limit - self.reported_tokens
                   - self.estimated_unknown_debit - self.reserved_inflight)

    def reserve(self, request_id: str, amount: int) -> None:
        if request_id in self._reservations:
            return  # idempotent: the same request is never reserved twice
        self._reservations[request_id] = max(0, amount)
        self.reserved_inflight += max(0, amount)

    def settle(self, request_id: str, reported: int | None, estimated: int,
               executed: bool = True) -> None:
        """Settle a reservation once; a repeated settlement does not double count.

        `executed=False` marks a request the provider refused before it ran (a 429
        or a connection fault). Such a request consumed no tokens, so charging the
        input estimate against the run budget would be a phantom debit that only
        makes the run stop earlier than the real spend justifies.
        """
        if request_id in self._settled:
            return
        self._settled.add(request_id)
        amount = self._reservations.pop(request_id, None)
        if amount is not None:
            self.reserved_inflight = max(0, self.reserved_inflight - amount)
        if reported is not None:
            self.reported_tokens += max(0, reported)
        elif executed:
            self.estimated_unknown_debit += max(0, estimated)

    def note_external_wait(self, seconds: float) -> None:
        """Push the wall deadline out by time the run spent blocked on a provider limit.

        A 429 cooldown is the account's limit, not the agent's work; without this
        the run is charged wall clock for waiting and dies mid-exploit.
        """
        if self.wall_deadline is not None:
            self.wall_deadline += max(0.0, float(seconds))

    def estimate_input(self, messages: list[dict[str, Any]],
                       tools: list[dict[str, Any]] | None) -> int:
        return estimate_messages(messages) + estimate_tools(tools)

    def admit(self, *, estimated_input: int, output_limit: int,
              request_id: str = "") -> AdmissionDecision:
        """Check the context window and the run budget; shrink the output if needed."""
        if self.wall_deadline is not None and time.monotonic() >= self.wall_deadline:
            return AdmissionDecision(False, 0, estimated_input, "deadline_expired",
)
        limit = max(self.min_output_tokens, output_limit)
        # 1. the model must be able to hold the request at all
        while limit > self.min_output_tokens and (
                estimated_input + limit + self.context_margin > self.context_window):
            limit = max(self.min_output_tokens, limit // 2)
        if estimated_input + limit + self.context_margin > self.context_window:
            return AdmissionDecision(False, 0, estimated_input, "context_window_exceeded")
        # 2. the run must be able to pay for it
        while limit > self.min_output_tokens and (
                estimated_input + limit + self.budget_margin > self.remaining_control()):
            limit = max(self.min_output_tokens, limit // 2)
        if estimated_input + limit + self.budget_margin > self.remaining_control():
            return AdmissionDecision(False, 0, estimated_input, "run_budget_exceeded")
        if request_id:
            self.reserve(request_id, estimated_input + limit)
        return AdmissionDecision(True, limit, estimated_input, "admitted",
                                 reserved=estimated_input + limit)
