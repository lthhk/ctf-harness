"""An empty completion is a backend hiccup, not a decision.

SiliconFlow returned HTTP 200 with no content and no tool call.  The run
counted it as an invalid action, the model answered empty again on the
repair attempts, and the run ended "EXHAUSTED / empty_response" although
the very same request worked a second later.
"""
from __future__ import annotations

from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.base import LLMResponse


class _FlakyClient:
    """Empty once, then a normal answer."""

    def __init__(self):
        self.calls = 0

    def generate(self, messages, tools, cfg):
        self.calls += 1
        if self.calls == 1:
            return LLMResponse(text="", tool_calls=[], input_tokens=10, output_tokens=5)
        return LLMResponse(text="done", tool_calls=[], input_tokens=10, output_tokens=5)


def test_an_empty_completion_is_retried():
    client = _FlakyClient()
    gateway = Gateway(client, {}, retry_delay=0)
    response = gateway.generate([{"role": "user", "content": "hi"}], [])
    assert client.calls == 2
    assert response.text == "done"


def test_a_run_of_empty_completions_hands_the_reply_back():
    """The caller keeps the last word: it has its own diagnostic for this."""
    class _AlwaysEmpty(_FlakyClient):
        def generate(self, messages, tools, cfg):
            self.calls += 1
            return LLMResponse(text="", tool_calls=[], input_tokens=10, output_tokens=5)

    client = _AlwaysEmpty()
    gateway = Gateway(client, {}, retry_delay=0, retries=1)
    response = gateway.generate([{"role": "user", "content": "hi"}], [])
    assert client.calls == 2
    assert response.text == ""
