"""A repeated candidate submission is a loop, not progress.

The progress policy judges every action that produces an observation. A
submission that comes back with the same verdict, again and again, is the
same kind of stall as a repeated web request — and it used to be invisible to
the tracker, so the run burned its whole token budget on it.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.base import LLMClient, LLMResponse
from ctf_harness.llm.gateway import Gateway
from ctf_harness.knowledge.manager import KnowledgeManager
from ctf_harness.retrieval.router import RetrievalRouter


class SameCandidateClient(LLMClient):
    """Submits the same candidate over and over."""

    def __init__(self, candidate: str = "flag{test}") -> None:
        self.candidate = candidate
        self.calls = 0

    def generate(self, messages, tools, cfg):  # noqa: ANN001, ANN201
        self.calls += 1
        return LLMResponse(
            text=json.dumps({"kind": "tool_call", "tool_name": "candidate.submit",
                              "arguments": {"candidate": self.candidate}}),
            tool_calls=[], request_id=f"req-{self.calls}",
            input_tokens=100, output_tokens=20, usage_source="reported",
            finish_reason="stop")


@pytest.fixture()
def settings(tmp_path):
    conf = Settings.load()
    conf.home = tmp_path
    return conf


def test_a_repeated_submission_is_stopped_by_the_refusal_budget(settings):
    """The run stops after the bounded refusals instead of burning the budget."""
    loaded = LocalChallengeAdapter(validators_root=settings.validators_root).load(
        PROJECT_ROOT / "challs" / "proto-gcd")
    # The range tasks have a format-only judge: a shape match is accepted and
    # the run keeps going. That is the case the loop rule has to bound.
    loaded.spec.flag.validator_ref = "format:test"
    retrieval = RetrievalRouter(settings)
    client = SameCandidateClient()
    orchestrator = Orchestrator(
        settings=settings, retrieval_router=retrieval,
        knowledge_manager=KnowledgeManager(settings, retrieval_router=retrieval))
    result = orchestrator.solve(loaded, Gateway(client, {}, retry_delay=0),
                                mock=True, max_steps=60)

    assert result.state.stop_code is not None
    assert result.state.stop_code.value == "flag_rejection_limit"
    # The policy bounds the loop; it does not let the run repeat forever.
    assert client.calls <= 8, f"the submission loop was not bounded: {client.calls} calls"


def test_the_submission_is_judged_by_the_progress_policy(settings):
    """The submission produces a progress assessment of its own."""
    loaded = LocalChallengeAdapter(validators_root=settings.validators_root).load(
        PROJECT_ROOT / "challs" / "proto-gcd")
    # The range tasks have a format-only judge: a shape match is accepted and
    # the run keeps going. That is the case the loop rule has to bound.
    loaded.spec.flag.validator_ref = "format:test"
    retrieval = RetrievalRouter(settings)
    client = SameCandidateClient()
    orchestrator = Orchestrator(
        settings=settings, retrieval_router=retrieval,
        knowledge_manager=KnowledgeManager(settings, retrieval_router=retrieval))
    result = orchestrator.solve(loaded, Gateway(client, {}, retry_delay=0),
                                mock=True, max_steps=60)

    events = [json.loads(line) for line in
              (result.run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
              if line.strip()]
    assessments = [e for e in events if e["event_type"] == "progress.assessed"]
    assert assessments, "the submission must be judged by the progress policy"
    # The assessment that stopped the run names the repeated action.
    stopped = [e for e in assessments if e["data"].get("state") == "unchanged"]
    assert stopped, "the repeated submission must be recorded as unchanged"


def test_different_candidates_are_not_a_loop(settings):
    """Submitting a different candidate is progress, not a repeat."""
    class VaryingClient(SameCandidateClient):
        def generate(self, messages, tools, cfg):  # noqa: ANN001, ANN201
            self.calls += 1
            return LLMResponse(
                text=json.dumps({"kind": "tool_call", "tool_name": "candidate.submit",
                                  "arguments": {"candidate": f"flag{{value{self.calls}}}"}}),
                tool_calls=[], request_id=f"req-{self.calls}",
                input_tokens=100, output_tokens=20, usage_source="reported",
                finish_reason="stop")

    loaded = LocalChallengeAdapter(validators_root=settings.validators_root).load(
        PROJECT_ROOT / "challs" / "proto-gcd")
    # The range tasks have a format-only judge: a shape match is accepted and
    # the run keeps going. That is the case the loop rule has to bound.
    loaded.spec.flag.validator_ref = "format:test"
    retrieval = RetrievalRouter(settings)
    client = VaryingClient()
    orchestrator = Orchestrator(
        settings=settings, retrieval_router=retrieval,
        knowledge_manager=KnowledgeManager(settings, retrieval_router=retrieval))
    result = orchestrator.solve(loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=60)

    # Distinct candidates are progress, so the progress policy must not call
    # them an unchanged repeat.  The run ends on the refusal budget instead.
    events = [json.loads(line) for line in
              (result.run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
              if line.strip()]
    unchanged = [e for e in events if e["event_type"] == "progress.assessed"
                 and e["data"].get("state") == "unchanged"]
    assert not unchanged, "distinct candidates must not be recorded as a repeat"
    assert result.state.stop_code is not None
    assert result.state.stop_code.value == "flag_rejection_limit"
