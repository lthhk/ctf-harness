"""The delivery protocol: a run ends when the model says so.

`candidate.submit` registers a candidate; it never ends the run by itself. On a
format-only task the model delivers its best candidate with `finish`, and the
run ends as an unverified delivery — not as a stall.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.knowledge.manager import KnowledgeManager
from ctf_harness.llm.base import LLMClient, LLMResponse
from ctf_harness.llm.gateway import Gateway
from ctf_harness.retrieval.router import RetrievalRouter
from ctf_harness.tools.registry import ToolRegistry


class ScriptedClient(LLMClient):
    """Replays a fixed list of native tool calls."""

    def __init__(self, calls: list[dict]):
        self.calls = list(calls)
        self.index = 0

    def generate(self, messages, tools, model_config):  # noqa: ANN001, ANN201
        if self.index >= len(self.calls):
            # The script is over: stop, the way the real mock does.
            return LLMResponse(text=json.dumps({"kind": "finish", "status": "abort",
                                                "summary": "script exhausted"}),
                               tool_calls=[], request_id="req-end",
                               input_tokens=10, output_tokens=5, usage_source="reported",
                               finish_reason="stop")
        call = self.calls[self.index]
        self.index += 1
        return LLMResponse(
            text=json.dumps(call, ensure_ascii=False),
            tool_calls=[], request_id=f"req-{self.index}",
            input_tokens=10, output_tokens=5, usage_source="reported",
            finish_reason="tool_calls")


@pytest.fixture()
def settings(tmp_path):
    conf = Settings.load()
    conf.home = tmp_path
    return conf


def _run(settings, calls, task_dir: str = "proto-gcd"):
    loaded = __import__("ctf_harness.adapters.local_dir", fromlist=["LocalChallengeAdapter"]) \
        .LocalChallengeAdapter(validators_root=settings.validators_root).load(
            PROJECT_ROOT / "challs" / task_dir)
    retrieval = RetrievalRouter(settings)
    orchestrator = Orchestrator(
        settings=settings, retrieval_router=retrieval,
        knowledge_manager=KnowledgeManager(settings, retrieval_router=retrieval))
    return orchestrator.solve(loaded, Gateway(ScriptedClient(calls), {}), mock=True, max_steps=20)


def test_the_finish_tool_is_offered_to_the_model(settings):
    registry = ToolRegistry(settings)
    names = [schema["function"]["name"] for schema in registry.tool_schemas_for_llm("base")]
    assert "finish" in names
    for profile in ("base", "crypto-basic", "web-basic", "pwn-basic", "reverse-basic",
                    "forensics-basic"):
        allowed = settings.profile(profile).get("allowed_tools", [])
        assert "finish" in allowed, profile


def test_a_native_finish_delivers_the_candidate(settings):
    """A delivery the validator refused ends the run, and it is not a success."""
    result = _run(settings, [
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{proto-gcd-2f7a}"}},
        {"kind": "tool_call", "tool_name": "finish",
         "arguments": {"status": "candidate_found", "candidate_flag": "flag{proto-gcd-2f7a}",
                       "summary": "best effort"}},
    ])
    assert result.state.status.value == "STOPPED"
    assert result.state.stop_code.value == "candidate_rejected"
    assert result.state.candidates, "the candidate must be registered"
    assert result.state.candidates[0].format_verdict in ("valid", "invalid")
    # The delivery is not a verification.
    assert result.state.verification_status.value != "VERIFIED"


def test_the_legacy_json_finish_still_works(settings):
    """The old protocol must keep working."""
    result = _run(settings, [
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{proto-gcd-2f7a}"}},
        {"kind": "finish", "status": "candidate_found",
         "candidate_flag": "flag{proto-gcd-2f7a}", "summary": "best effort"},
    ])
    assert result.state.status.value == "STOPPED"


def test_finish_without_a_candidate_asks_for_one(settings):
    """The run continues when the model wants to deliver nothing."""
    result = _run(settings, [
        {"kind": "tool_call", "tool_name": "finish",
         "arguments": {"status": "candidate_found"}},
        {"kind": "tool_call", "tool_name": "finish",
         "arguments": {"status": "abort", "summary": "no candidate"}},
    ])
    assert result.state.status.value == "STOPPED"
    assert result.state.stop_code.value == "model_stopped"


def test_finish_does_not_spend_the_tool_call_budget(settings):
    result = _run(settings, [
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{proto-gcd-2f7a}"}},
        {"kind": "tool_call", "tool_name": "finish",
         "arguments": {"status": "candidate_found", "candidate_flag": "flag{proto-gcd-2f7a}"}},
    ])
    # Neither the registration nor the delivery spends a tool call: both are
    # harness actions, not tool executions.
    assert result.state.budget.tool_calls_used == 0
