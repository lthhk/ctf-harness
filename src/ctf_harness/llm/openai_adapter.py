"""OpenAI-compatible backend adapter (design doc §4.5)."""
from __future__ import annotations

import os
from typing import Any

import openai
from openai import OpenAI

from .base import BackendError, LLMClient, LLMResponse, ModelOrigin

# Per-request tuning the backend understands; everything else stays harness-side.
_PASSTHROUGH_KEYS = ("temperature", "top_p", "max_output_tokens")


def _status_code(exc: BaseException) -> int | None:
    code = getattr(exc, "status_code", None)
    return code if isinstance(code, int) else None


def classify_openai_error(exc: BaseException) -> tuple[str, bool]:
    """Map an SDK exception to (error_code, retryable). Timeouts, connection
    faults, 5xx and 429 rate limits are retried; rate limits need a cooldown."""
    if isinstance(exc, (openai.APITimeoutError, TimeoutError)):
        return "timeout", True
    if isinstance(exc, openai.APIConnectionError):
        return "connection_error", True
    if isinstance(exc, openai.AuthenticationError):
        return "auth_error", False
    status = _status_code(exc)
    if isinstance(exc, openai.BadRequestError) or getattr(exc, "code", None) == "context_length_exceeded":
        if getattr(exc, "code", None) == "context_length_exceeded" or "context length" in str(exc).lower():
            return "context_length_exceeded", False
        return "bad_request", False
    text = str(exc).lower()
    if any(marker in text for marker in ("insufficient balance", "insufficient quota",
                                         "exceeded your current quota", "billing",
                                         "arrearage", "no credits", "account balance")):
        # A permanent quota problem (no balance, no reset) must not be retried
        # as if it were a temporary burst limit, and it is not a harness fault.
        return "quota_exhausted", False
    if isinstance(exc, openai.RateLimitError):
        return "rate_limited", True
    if status == 402:
        # The provider asks for payment: the account state, not a fault and not
        # a task failure.
        return "quota_exhausted", False
    if status is not None and status >= 500:
        return "server_error", True
    if status is not None:
        return f"http_error_{status}", False
    return "unknown", False


def _sanitise_proxy_env() -> None:
    """Remove IPv6 literals from the proxy bypass list.

    The HTTP client cannot parse an entry like "[::1]" in no_proxy and refuses to
    start, which would look like a broken backend instead of a broken variable.
    """
    import re
    for name in ("no_proxy", "NO_PROXY"):
        raw = os.environ.get(name)
        if not raw or "[" not in raw:
            continue
        cleaned = ",".join(part for part in raw.split(",")
                           if part.strip() and not re.fullmatch(r"\[[0-9a-fA-F:]+\]", part.strip()))
        os.environ[name] = cleaned


class OpenAICompatClient(LLMClient):
    origin = ModelOrigin.REAL_MODEL
    backend_name = "openai-compatible"

    def __init__(self, base_url: str, api_key: str, model: str, backend_version: str = "unknown",
                 timeout: float = 120.0, requires_key: bool = True):
        self.model = model
        self.backend_version = backend_version
        _sanitise_proxy_env()
        # Retries belong to the Gateway so each attempt is recorded as its own call.
        headers: dict[str, str] | None = None
        if not requires_key:
            # An anonymous endpoint rejects a bearer token it cannot verify, so the
            # SDK's Authorization header is blanked rather than carrying a
            # placeholder. `default_headers` is merged after the auth headers.
            headers = {"Authorization": ""}
        self.client = OpenAI(base_url=base_url, api_key=api_key or "not-required",
                             timeout=timeout, max_retries=0, default_headers=headers)

    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> "OpenAICompatClient":
        # A profile may point at a fixed endpoint (a local gateway) instead of
        # the environment; the env vars stay the default.
        base_url = cfg.get("base_url") or os.environ.get(cfg.get("base_url_env", "LLM_BASE_URL"), "")
        requires_key = bool(cfg.get("requires_key", True))
        api_key = cfg.get("api_key") or os.environ.get(cfg.get("api_key_env", "LLM_API_KEY"), "")
        model = os.environ.get(cfg.get("model_env", "LLM_MODEL"), cfg.get("model_id", "Qwen/Qwen3-14B"))
        if not base_url or (requires_key and not api_key):
            raise RuntimeError(
                "OpenAI-compatible backend requires base_url and api_key via environment variables "
                f"({cfg.get('base_url_env')}, {cfg.get('api_key_env')})."
            )
        timeout = float(cfg.get("timeouts", {}).get("request_s", 120))
        return cls(base_url=base_url, api_key=api_key, model=model, timeout=timeout,
                   requires_key=requires_key)

    def generate(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 model_config: dict[str, Any]) -> LLMResponse:
        params = {k: v for k, v in model_config.items() if k in _PASSTHROUGH_KEYS}
        params["max_tokens"] = params.pop("max_output_tokens", 2048)
        thinking = bool(model_config.get("thinking", True))
        extra: dict[str, Any] = {}
        if "top_k" in model_config:
            extra["top_k"] = model_config["top_k"]
        if "min_p" in model_config:
            extra["min_p"] = model_config["min_p"]
        # enable_thinking is a vLLM/SGLang extension passed via extra_body, never leaked upward.
        extra["chat_template_kwargs"] = {"enable_thinking": thinking}
        kwargs: dict[str, Any] = {
            "model": self.model, "messages": messages, "max_tokens": params["max_tokens"],
        }
        if "temperature" in params:
            kwargs["temperature"] = params["temperature"]
        if "top_p" in params:
            kwargs["top_p"] = params["top_p"]
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        if extra:
            kwargs["extra_body"] = extra
        timeout = model_config.get("request_timeout_s")
        client = self.client
        if timeout:
            # The remaining run deadline may be shorter than the configured timeout.
            client = self.client.with_options(timeout=float(timeout))
        try:
            resp = client.chat.completions.create(**kwargs)
        except Exception as exc:  # noqa: BLE001 - normalize to BackendError for the Gateway
            code, retryable = classify_openai_error(exc)
            raise BackendError(code, retryable, f"{type(exc).__name__}: {exc}"[:400]) from exc
        choice = resp.choices[0]
        msg = choice.message
        tool_calls = []
        if getattr(msg, "tool_calls", None):
            for tc in msg.tool_calls:
                tool_calls.append({
                    "id": tc.id,
                    "function": {"name": tc.function.name, "arguments": tc.function.arguments},
                })
        reasoning = getattr(msg, "reasoning_content", "") or ""
        content = msg.content or ""
        raw_message: dict[str, Any] | None = None
        if not content and not tool_calls and not reasoning:
            # Every parsed field is empty while the provider billed output
            # tokens: keep what it actually sent, and salvage a reply if the
            # text lives in a field this adapter does not know about.
            try:
                raw_message = msg.model_dump(exclude_none=True)
            except Exception:  # noqa: BLE001 - diagnostics must never break a call
                raw_message = {"repr": repr(msg)[:2000]}
            for key in ("content", "text", "output", "answer", "message"):
                value = (raw_message or {}).get(key)
                if isinstance(value, str) and value.strip():
                    content = value
                    break
        usage = getattr(resp, "usage", None)
        prompt_tokens = getattr(usage, "prompt_tokens", None) if usage else None
        completion_tokens = getattr(usage, "completion_tokens", None) if usage else None
        input_tokens = prompt_tokens if isinstance(prompt_tokens, int) else None
        output_tokens = completion_tokens if isinstance(completion_tokens, int) else None
        return LLMResponse(
            text=content,
            tool_calls=tool_calls,
            reasoning_content=reasoning,
            raw_message=raw_message,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            finish_reason=choice.finish_reason or "",
            request_id=getattr(resp, "id", "") or "",
            backend_model_id=getattr(resp, "model", "") or self.model,
            usage_source="reported" if input_tokens is not None or output_tokens is not None else "unknown",
        )
