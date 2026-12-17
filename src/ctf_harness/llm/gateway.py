"""LLM Gateway: selects backend, classifies errors, records every actual request.

Token accounting is per request: a `ModelCallRecord` is emitted for each attempt
(including retries and parse-repair requests), with usage marked reported,
estimated or unknown. Missing usage is never filled with zero.
"""
from __future__ import annotations

import time
from typing import Any

from .base import BackendError, LLMClient, LLMResponse, ModelCallObserver, ModelCallRecord, ModelOrigin, new_request_id
from .mock_adapter import MockLLMClient
from .openai_adapter import OpenAICompatClient

RETRYABLE_CODES = {"timeout", "connection_error", "server_error"}


class LLMError(RuntimeError):
    def __init__(self, message: str, error_code: str = "unknown"):
        super().__init__(message)
        self.error_code = error_code


def _error_code(exc: Exception) -> tuple[str, bool]:
    if isinstance(exc, BackendError):
        return exc.error_code, exc.retryable
    if isinstance(exc, TimeoutError):
        return "timeout", True
    if isinstance(exc, ConnectionError):
        return "connection_error", True
    return "unknown", False


class Gateway:
    """Unified internal interface; backend-specific params stay in adapters."""

    def __init__(self, client: LLMClient, settings_config: dict[str, Any], retries: int = 2,
                 retry_delay: float = 0.5):
        self.client = client
        self.config = settings_config
        self.retries = retries
        self.retry_delay = retry_delay
        self.observers: list[ModelCallObserver] = []
        self.calls: list[ModelCallRecord] = []
        # Optional admission controller: every request passes through it.
        self.admission: Any = None
        # Optional shared quota: the account's limits live outside this process.
        self.quota: Any = None
        self.run_id: str = ""
        # Optional cancellation check used while waiting for shared quota.
        self.cancel_check: Any = None
        # How long a request may wait for a slot of the shared quota.
        self.quota_wait_timeout_s: float = 300.0
        # Optional lifecycle callback for the admission and settlement facts.
        self.on_request_event: Any = None
        # Optional callback for time blocked on a provider limit. The run's wall
        # clock exists to bound the agent's own work; a 429 cooldown is the
        # account's limit, so the owner of the clock is told to exclude it.
        self.on_external_wait: Any = None

    def _note_external_wait(self, seconds: float) -> None:
        callback = self.on_external_wait
        if callable(callback):
            try:
                callback(max(0.0, float(seconds)))
            except Exception:  # noqa: BLE001 - a bookkeeping hook never breaks a request
                pass

    def set_admission(self, controller: Any) -> None:
        """Attach the run's admission controller (budget, window, deadline)."""
        self.admission = controller

    def set_quota(self, quota: Any, run_id: str = "") -> None:
        """Attach the shared quota coordinator for this provider account."""
        self.quota = quota
        if run_id:
            self.run_id = run_id

    @classmethod
    def build(cls, model_cfg: dict[str, Any], mock: bool = False, mock_script: Any = None,
              settings: Any = None) -> "Gateway":
        project_root = getattr(settings, "project_root", None)
        if mock or model_cfg.get("backend") == "mock":
            script = mock_script
            if script is None and settings is not None:
                script = settings.mock_script_path()
            client: LLMClient = MockLLMClient(script)
        else:
            client = OpenAICompatClient.from_config(model_cfg)
        # The effective config carries `retries` at the top level; a raw model
        # config keeps it under `timeouts`. Read both, most specific first.
        timeouts = model_cfg.get("timeouts", {}) or {}
        retries = model_cfg.get("retries", timeouts.get("retries", 2))
        return cls(client, model_cfg, retries=int(retries))

    def _configured_request_timeout(self) -> float:
        """The timeout a profile asks for, whichever place it keeps it.

        A model profile keeps the timeout under ``timeouts``; an effective
        config carries it at the top level.  Reading only one of them makes a
        configured value silently fall back to the default.
        """
        timeouts = self.config.get("timeouts", {}) or {}
        return float(self.config.get("request_s", timeouts.get("request_s", 120)))

    def _request_event(self, kind: str, data: dict[str, Any]) -> None:
        """Report the admission and settlement facts of one request."""
        if self.on_request_event is None:
            return
        try:
            self.on_request_event(kind, data)
        except Exception:  # noqa: BLE001 - bookkeeping never breaks a request
            pass

    @property
    def origin(self) -> ModelOrigin:
        return self.client.origin

    @property
    def backend_name(self) -> str:
        return self.client.backend_name

    @property
    def model(self) -> str:
        return str(getattr(self.client, "model", "") or self.config.get("model_id", "unknown"))

    def add_observer(self, observer: ModelCallObserver) -> None:
        self.observers.append(observer)

    @property
    def total_input_tokens(self) -> int:
        return sum(c.input_tokens for c in self.calls if c.input_tokens is not None)

    @property
    def total_output_tokens(self) -> int:
        return sum(c.output_tokens for c in self.calls if c.output_tokens is not None)

    @property
    def unknown_usage_calls(self) -> int:
        return sum(1 for c in self.calls if c.input_tokens is None or c.output_tokens is None)

    def _emit(self, record: ModelCallRecord, observer: ModelCallObserver | None) -> None:
        self.calls.append(record)
        for sink in (*self.observers, *([observer] if observer else [])):
            sink(record)

    def _request_config(self, sampling: dict[str, Any] | None) -> dict[str, Any]:
        # Merge model-level config fields (e.g. thinking) without leaking them as raw params.
        cfg = {k: v for k, v in (sampling or {}).items() if k not in ("model_revision", "tokenizer_revision")}
        ctx = self.config.get("context", {})
        if "max_output_tokens" not in cfg and ctx.get("max_output_tokens"):
            cfg["max_output_tokens"] = int(ctx["max_output_tokens"])
        if "thinking" not in cfg and "thinking_default" in self.config:
            cfg["thinking"] = bool(self.config["thinking_default"])
        return cfg

    def _settle_call(self, resp: LLMResponse, decision: Any, request_id: str, attempt: int,
                     start: float, observer: ModelCallObserver | None, lease: Any,
                     error_code: str | None = None, latency_ms: int | None = None,
                     generation_id: str = "", turn_id: str | None = None,
                     purpose: str = "action") -> None:
        """Release the reservation and report one model call, good or empty."""
        if self.admission is not None:
            reported = None
            if resp.input_tokens is not None and resp.output_tokens is not None \
                    and resp.usage_source == "reported":
                reported = resp.input_tokens + resp.output_tokens
            estimate = decision.estimated_input if decision else 0
            estimate += int(resp.output_tokens or 0)
            self.admission.settle(request_id, reported, estimate)
        if self.quota is not None:
            reported_total = None
            if resp.input_tokens is not None and resp.output_tokens is not None \
                    and resp.usage_source == "reported":
                reported_total = resp.input_tokens + resp.output_tokens
            self.quota.settle(lease, reported_tokens=reported_total)
        self._request_event("settled", {
            "request_id": request_id, "generation_id": generation_id,
            "turn_id": turn_id, "purpose": purpose,
            "reported_tokens": (resp.input_tokens + resp.output_tokens)
            if (resp.input_tokens is not None and resp.output_tokens is not None
                and resp.usage_source == "reported") else None,
            "usage_source": resp.usage_source,
        })
        self._emit(
            ModelCallRecord(
                request_id=resp.request_id, attempt=attempt, model=resp.backend_model_id or self.model,
                input_tokens=resp.input_tokens, output_tokens=resp.output_tokens,
                usage_source=resp.usage_source, finish_reason=resp.finish_reason,
                latency_ms=latency_ms if latency_ms is not None
                else int((time.monotonic() - start) * 1000),
                error_code=error_code,
                turn_id=turn_id, purpose=purpose,
                generation_id=generation_id,
            ),
            observer,
        )

    def generate(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        sampling: dict[str, Any] | None = None,
        *,
        observer: ModelCallObserver | None = None,
        turn_id: str | None = None,
        purpose: str = "action",
        generation_id: str = "",
    ) -> LLMResponse:
        cfg = self._request_config(sampling)
        attempt = 0
        while True:
            attempt += 1
            start = time.monotonic()
            local_request_id = new_request_id()
            decision = None
            lease = None
            if self.quota is not None:
                estimated = self.admission.estimate_input(messages, tools) if self.admission is not None \
                    else 0
                wait_started = time.monotonic()
                lease = self.quota.wait_for_capacity(
                    request_id=local_request_id, run_id=self.run_id,
                    estimated_tokens=max(1, estimated),
                    timeout_s=self.quota_wait_timeout_s,
                    cancelled=(self.cancel_check if self.cancel_check else None),
                )
                self._note_external_wait(time.monotonic() - wait_started)
                if lease is None:
                    # No slot in time. A cancelled run and a busy account are
                    # different facts and must not share one message.
                    cancelled = bool(self.cancel_check and self.cancel_check())
                    if cancelled:
                        raise LLMError("cancelled while waiting for the shared quota",
                                       "cancelled")
                    raise LLMError(
                        "the shared quota did not free a slot in time", "quota_unavailable")
            try:
                if self.admission is not None:
                    estimated_input = self.admission.estimate_input(messages, tools)
                    if self.admission.wall_deadline is not None:
                        remaining = self.admission.wall_deadline - time.monotonic()
                        configured = self._configured_request_timeout()
                        cfg["request_timeout_s"] = max(1, int(min(configured, remaining)))
                    decision = self.admission.admit(
                        estimated_input=estimated_input,
                        output_limit=int(cfg.get("max_output_tokens") or 0),
                        request_id=local_request_id,
                    )
                    if not decision.allowed:
                        raise LLMError(
                            f"request not admitted: {decision.reason}", "admission_denied")
                    cfg["max_output_tokens"] = decision.output_limit
                    self._request_event("admitted", {
                        "request_id": local_request_id, "generation_id": generation_id,
                        "turn_id": turn_id, "purpose": purpose,
                        "estimated_input": decision.estimated_input,
                        "output_limit": decision.output_limit,
                        "reserved": decision.reserved,
                        "reason": decision.reason,
                    })
                try:
                    resp = self.client.generate(messages, tools, cfg)
                except Exception as exc:  # noqa: BLE001 - classify, record, retry only transient faults
                    code, retryable = _error_code(exc)
                    self._emit(
                        ModelCallRecord(
                            request_id=local_request_id, attempt=attempt, model=self.model,
                            input_tokens=None, output_tokens=None, usage_source="unknown",
                            latency_ms=int((time.monotonic() - start) * 1000), error_code=code,
                            turn_id=turn_id, purpose=purpose, generation_id=generation_id,
                        ),
                        observer,
                    )
                    if self.admission is not None:
                        # A provider-side refusal (429, connection fault) ran nothing,
                        # so it must not be charged the input estimate. Only a request
                        # that actually reached the model and still reported no usage
                        # is debited as unknown.
                        self.admission.settle(local_request_id, None,
                                              decision.estimated_input if decision else 0,
                                              executed=False)
                    if self.quota is not None and code == "rate_limited":
                        # A rate limit becomes a shared cooldown for every run of this account.
                        self.quota.note_rate_limited(getattr(exc, "retry_after_s", None))
                    if retryable and attempt <= self.retries:
                        delay = self.retry_delay * (2 ** (attempt - 1))
                        if code == "rate_limited":
                            # Provider-side concurrency/TPM limits need a longer cooldown
                            # than transient network faults.
                            delay = max(delay, 10.0 * attempt)
                        delay = min(delay, 30.0)
                        # Waiting out an account limit is not the agent's work.
                        # A generic transient fault is: only a rate limit is
                        # excluded from the run's wall clock.
                        if code == "rate_limited":
                            self._note_external_wait(delay)
                        time.sleep(delay)
                        continue
                    raise LLMError(
                        f"LLM request failed after {attempt} attempt(s) [{code}]: {exc}", code
                    ) from exc
                latency_ms = int((time.monotonic() - start) * 1000)
                resp.request_id = resp.request_id or local_request_id
                if resp.latency_ms is None:
                    resp.latency_ms = latency_ms
                if not (resp.text or "").strip() and not resp.tool_calls:
                    # Every turn of this protocol carries text or a tool call.
                    # An empty completion is a backend hiccup, not a decision:
                    # retrying the same request costs one turn, while counting it
                    # as an invalid action ends a run that was going fine.
                    self._settle_call(resp, decision, local_request_id, attempt, start,
                                      observer, lease, error_code="empty_response")
                    # An empty reply is usually deterministic for the same request:
                    # resending it four more times costs four full input bills and
                    # changes nothing. One retry covers a transient hiccup; the
                    # caller decides what to do with a second empty reply.
                    if attempt <= min(1, self.retries):
                        delay = min(self.retry_delay * (2 ** (attempt - 1)), 30.0)
                        time.sleep(delay)
                        continue
                    # The retries are used up: hand the empty reply back so the
                    # caller can apply its own diagnostic to the model.
                    return resp
                self._settle_call(resp, decision, local_request_id, attempt, start,
                                  observer, lease, latency_ms=latency_ms,
                                  generation_id=generation_id, turn_id=turn_id,
                                  purpose=purpose)
                return resp
            finally:
                # Every exit path releases the lease: an unsettled lease holds the
                # account's concurrency slot until it expires, and the next run of
                # this account then waits for a slot that is not coming.
                if self.quota is not None and lease is not None:
                    self.quota.settle(lease, reported_tokens=None)
