"""
Deterministic Mock LLM: replays a scripted action sequence from a JSONL fixture.

The fixture contains AgentAction JSON objects (tool_call / finish). Used for
offline tests and the smoke challenge so no cloud API key is required. Each call
consumes one line; the sequence drives a genuine read->write->execute->finish loop.
Mock responses are marked origin=test; they never count as real model usage.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from .base import LLMClient, LLMResponse, ModelOrigin, new_request_id


class MockLLMClient(LLMClient):
    origin = ModelOrigin.TEST
    backend_name = "mock"

    def __init__(self, script_path: Path | str | None = None):
        self.model = "mock"
        self.script_path = Path(script_path) if script_path else None
        self._actions: list[dict[str, Any]] = []
        self._cursor = 0
        self._requests = 0
        if self.script_path and self.script_path.exists():
            self._actions = [
                json.loads(line) for line in self.script_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

    def set_actions(self, actions: list[dict[str, Any]]) -> None:
        self._actions = actions
        self._cursor = 0

    def generate(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]],
                 model_config: dict[str, Any]) -> LLMResponse:
        start = time.monotonic()
        self._requests += 1
        if self._cursor >= len(self._actions):
            # Default terminal action when script exhausted: abort cleanly.
            action = {"kind": "finish", "status": "abort", "summary": "mock script exhausted"}
        else:
            action = self._actions[self._cursor]
            self._cursor += 1
        return LLMResponse(
            text=json.dumps(action, ensure_ascii=False),
            tool_calls=[],
            input_tokens=max(1, sum(len(str(m.get("content", ""))) for m in messages) // 4),
            output_tokens=max(1, len(json.dumps(action)) // 4),
            finish_reason="stop",
            request_id=new_request_id(),
            backend_model_id="mock",
            usage_source="estimated",
            latency_ms=int((time.monotonic() - start) * 1000),
        )
