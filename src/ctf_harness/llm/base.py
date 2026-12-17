"""LLMClient unified interface (design doc §4.5.1)."""
from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable


class ModelOrigin(str, Enum):
    REAL_MODEL = "real_model"
    TEST = "test"


def new_request_id() -> str:
    return f"req-{uuid.uuid4().hex[:16]}"


@dataclass
class LLMResponse:
    """Normalized backend response. Missing usage is None, never 0."""

    text: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    reasoning_content: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    finish_reason: str = ""
    request_id: str = ""
    backend_model_id: str = ""
    usage_source: str = "unknown"  # reported | estimated | unknown
    latency_ms: int | None = None
    error_code: str | None = None
    # What the backend actually sent when the parsed fields are all empty.
    # A provider can bill hundreds of output tokens and return nothing in
    # content/reasoning/tool_calls; without this the failure has no evidence.
    raw_message: dict[str, Any] | None = None


@dataclass
class ModelCallRecord:
    """One record per actual request to the backend, including retries and repairs."""

    request_id: str
    attempt: int
    model: str
    input_tokens: int | None
    output_tokens: int | None
    usage_source: str
    finish_reason: str = ""
    latency_ms: int | None = None
    error_code: str | None = None
    turn_id: str | None = None
    # One generation call inside a decision turn. A repair is a new generation;
    # a network retry of the same generation is a new request with the same id.
    generation_id: str = ""
    purpose: str = "action"  # action | repair | compaction | summary

    @property
    def ok(self) -> bool:
        return self.error_code is None


ModelCallObserver = Callable[[ModelCallRecord], None]


class BackendError(RuntimeError):
    """Adapter-level failure with a stable error code and retry classification."""

    def __init__(self, code: str, retryable: bool, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.error_code = code
        self.retryable = retryable


class LLMClient(ABC):
    origin: ModelOrigin = ModelOrigin.REAL_MODEL
    backend_name: str = "openai-compatible"

    @abstractmethod
    def generate(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 model_config: dict[str, Any]) -> LLMResponse:
        """Generate the next model response. Backend-specific quirks handled by adapters."""
        ...

