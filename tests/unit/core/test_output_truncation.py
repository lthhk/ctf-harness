"""A reply cut off at the output cap is our budget, not a backend fault.

The reasoning tokens of a thinking model come out of the same output budget as
the action, so a reply can hit the cap before it carries an action at all. The
harness used to report that as "the backend returned empty content", which
hides the real cause (the output cap was too small for the mode).
"""
from __future__ import annotations

from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.base import LLMResponse


def _response(**kwargs) -> LLMResponse:
    base = {"text": "", "tool_calls": [], "finish_reason": "length",
            "backend_model_id": "Qwen/Qwen3-14B", "request_id": "req-1"}
    return LLMResponse(**{**base, **kwargs})


def _orchestrator() -> Orchestrator:
    from ctf_harness.config import Settings

    return Orchestrator(settings=Settings.load())


def test_an_empty_truncated_reply_is_truncation_not_a_backend_fault():
    action, error_type, detail = _orchestrator()._parse_action(_response())
    assert action is None
    assert error_type == "output_truncated"
    assert "max_output_tokens" in detail


def test_a_genuinely_empty_reply_is_still_a_backend_fault():
    action, error_type, detail = _orchestrator()._parse_action(
        _response(finish_reason="stop"))
    assert action is None
    assert error_type == "empty_response"


def test_thinking_mode_gets_room_for_the_action():
    """Reasoning and the action share one budget, so the cap must grow."""
    from ctf_harness.config import Settings

    settings = Settings.load()
    plain = settings.output_limit("qwen3-14b", thinking=False)
    thinking = settings.output_limit("qwen3-14b", thinking=True)
    assert thinking > plain
    # The input budget follows the same number, so the two stay consistent.
    assert settings.input_budget("qwen3-14b", thinking=True) == \
        settings.input_budget("qwen3-14b", thinking=False) - (thinking - plain)
