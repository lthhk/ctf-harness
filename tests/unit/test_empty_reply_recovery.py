"""An empty backend reply must not be treated as a protocol violation.

The real failure this pins down: the backend answered HTTP 200 with no content
and no tool call. The harness appended the same `[动作协议错误 empty_response]`
diagnostic as a user message on every attempt, so the projection grew by one
identical message per attempt until it crossed the budget and was compacted down
to a state block - the exact shape the code says must never be produced while
recovering. Sixteen identical requests later the run ended EXHAUSTED with 39
steps and ~370k tokens still unused.
"""
from __future__ import annotations

import json

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import Settings
from ctf_harness.core.context_manager import ContextManager
from ctf_harness.core.orchestrator import MAX_EMPTY_TURN_RETRIES, Orchestrator
from ctf_harness.llm.base import LLMResponse, ModelOrigin, new_request_id
from ctf_harness.llm.gateway import Gateway
from ctf_harness.models.run import RunState, StopCode
from ctf_harness.verify.flag_validator import LocalFlagValidator


class _AlwaysEmpty:
    origin = ModelOrigin.TEST
    backend_name = "scripted"

    def __init__(self):
        self.requests: list[list[dict]] = []

    def generate(self, messages, tools, model_config) -> LLMResponse:
        self.requests.append([dict(m) for m in messages])
        return LLMResponse(text="", tool_calls=[], finish_reason="stop", input_tokens=100,
                           output_tokens=20, usage_source="estimated",
                           request_id=new_request_id(), backend_model_id="mock")


def _reply(text: str = "", tool_calls: list[dict] | None = None) -> LLMResponse:
    return LLMResponse(text=text, tool_calls=tool_calls or [], finish_reason="stop",
                       input_tokens=100, output_tokens=20, usage_source="estimated",
                       request_id=new_request_id(), backend_model_id="mock")


@pytest.fixture
def challenge(tmp_path):
    root = tmp_path / "chall"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "note.txt").write_text("n = p * q\n", encoding="utf-8")
    (root / "description.md").write_text("find the flag", encoding="utf-8")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: unit\ntitle: Unit\n"
        "description: description.md\nattachments: [attachments/note.txt]\n"
        "runtime: {kind: static, profile: crypto-basic, network_profile: offline}\n"
        "flag: {format_regex: '^flag\\{[^}]+\\}$', validator_ref: 'local:unit'}\n",
        encoding="utf-8")
    validators = tmp_path / "validators"
    validators.mkdir()
    (validators / "registry.yaml").write_text("validators:\n  local:unit: unit.flag.json\n",
                                              encoding="utf-8")
    (validators / "unit.flag.json").write_text(json.dumps({"salt": "s", "digest": "0" * 64}),
                                               encoding="utf-8")
    return LocalChallengeAdapter(validators_root=validators).load(root), validators


def test_an_empty_reply_adds_no_repair_message_to_the_history(challenge):
    """There is no protocol violation to correct, so nothing may be appended."""
    loaded, validators = challenge
    client = _AlwaysEmpty()
    result = Orchestrator(settings=Settings.load(),
                          local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0, retries=0), mock=True, max_steps=6)

    # Skill bodies and knowledge references are legitimately `user` messages; what
    # must not appear is a protocol-repair diagnostic for a reply that had no
    # protocol in it.
    diagnostics = [m.content for m in result.state.context.messages
                   if "动作协议错误" in (m.content or "") or "empty_response" in (m.content or "")]
    assert diagnostics == [], f"an empty reply produced repair feedback: {diagnostics[:1]}"
    assert result.state.stop_code == StopCode.EMPTY_RESPONSE


def test_the_recovery_budget_is_one_more_full_attempt(challenge):
    """The gateway already retried the request; the outer loop adds one attempt."""
    loaded, validators = challenge
    client = _AlwaysEmpty()
    result = Orchestrator(settings=Settings.load(),
                          local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0, retries=0), mock=True, max_steps=6)

    assert MAX_EMPTY_TURN_RETRIES == 1
    assert len(client.requests) == MAX_EMPTY_TURN_RETRIES + 1, (
        "one initial request plus one recovery attempt, not a growing pile of identical ones")
    # The retried request is the same one that just failed: no diagnostic was added.
    assert client.requests[-1] == client.requests[0]
    assert result.state.status.value == "EXHAUSTED"


def test_a_repeated_identical_message_is_projected_once():
    """A byte-identical repeat of the previous message carries no information."""
    manager = ContextManager(input_budget=8000)
    state = RunState(run_id="R-dup")
    manager.start(state, {"title": "Unit", "description": "d", "categories": [],
                          "network_profile": "offline"})
    manager.add_state(state, "# 当前状态\n状态=SOLVING")
    for _ in range(3):
        manager._append(state, "user", "同一个诊断", group="G-dup")
    projected = manager._project(state.context.messages, [], [], None)
    repeats = [m for m in projected if m.get("content") == "同一个诊断"]
    assert len(repeats) == 1, f"expected one copy, got {len(repeats)}"


def test_a_tool_result_is_never_deduplicated():
    """Tool results and tool calls carry unique ids; they must all survive."""
    manager = ContextManager(input_budget=8000)
    state = RunState(run_id="R-tool")
    manager.start(state, {"title": "Unit", "description": "d", "categories": [],
                          "network_profile": "offline"})
    manager.add_state(state, "# 当前状态\n状态=SOLVING")
    action = type("A", (), {"tool_name": "workspace.read", "arguments": {"path": "x"},
                            "hypothesis_id": None})()
    for _ in range(3):
        manager.add_tool_exchange(state, action, "same summary", [])
    projected = manager._project(state.context.messages, [], [], None)
    tools = [m for m in projected if m.get("role") == "tool"]
    assert len(tools) == 3
