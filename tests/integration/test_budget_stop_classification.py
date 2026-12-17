"""A budget termination is not an infrastructure fault.

The admission controller refuses a request when the run can no longer pay for
it. That ends the run with a budget stop code, so the failure attribution in
the metrics counts it as "budget_terminated" and not as "infrastructure_error".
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


class BudgetDrainingClient(LLMClient):
    """Answers with a tool call; the reported usage stays tiny."""

    def __init__(self) -> None:
        self.calls = 0

    def generate(self, messages, tools, cfg):  # noqa: ANN001, ANN201
        self.calls += 1
        return LLMResponse(
            text=json.dumps({"kind": "tool_call", "tool_name": "workspace.write",
                              "arguments": {"path": f"f{self.calls}.txt", "content": "x"}}),
            tool_calls=[], request_id=f"req-{self.calls}",
            input_tokens=10, output_tokens=5, usage_source="reported",
            finish_reason="stop")


@pytest.fixture()
def settings(tmp_path):
    conf = Settings.load()
    conf.home = tmp_path
    return conf


def _run(settings, budget_tokens: int):
    """One run whose first request is refused by the admission controller.

    The run's token limit is so small that the estimated input of the first
    request does not fit into it: the admission controller refuses before the
    request is dispatched, while the used budget is still zero.
    """
    loaded = LocalChallengeAdapter(validators_root=settings.validators_root).load(
        PROJECT_ROOT / "challs" / "proto-gcd")
    retrieval = RetrievalRouter(settings)
    client = BudgetDrainingClient()
    orchestrator = Orchestrator(
        settings=settings, retrieval_router=retrieval,
        knowledge_manager=KnowledgeManager(settings, retrieval_router=retrieval))
    profiles = dict(settings.policy.get("budget_profiles") or {})
    profiles["tiny"] = {"max_steps": 60, "max_tokens": budget_tokens,
                         "max_tool_calls": 60, "max_wall_time_s": 600,
                         "max_no_progress": 5, "max_flag_rejections": 3}
    settings.policy["budget_profiles"] = profiles
    result = orchestrator.solve(loaded, Gateway(client, {}, retry_delay=0),
                                mock=True, budget_profile="tiny")
    return result, client


def test_a_refused_request_ends_the_run_as_a_budget_stop(settings):
    """The run stops with a budget stop code, not with runtime_error."""
    result, client = _run(settings, budget_tokens=1500)

    assert client.calls == 0, "the request must not have been dispatched"
    assert result.state.status.value == "EXHAUSTED"
    assert result.state.stop_code.value == "token_budget_exhausted"
    assert result.state.stop_code.value != "runtime_error"


def test_the_failure_attribution_counts_it_as_a_budget_stop():
    """The metrics classify it as budget_terminated, not infrastructure_error."""
    from ctf_harness.evaluation.metrics import classify_failure

    assert classify_failure("EXHAUSTED", "NOT_CHECKED", "token_budget_exhausted") \
        == "budget_terminated"
    assert classify_failure("FAILED", "NOT_CHECKED", "runtime_error") \
        == "infrastructure_error"
