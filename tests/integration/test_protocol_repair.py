"""W2 protocol contract: every repair rebuilds the request and keeps the raw reply.

Covers the plan's regression cases T04, T05 and T06:
  * a text-only reply is diagnosed and the next request carries the diagnostic;
  * three invalid replies mean three requests, zero tool executions, and every
    raw reply stays readable;
  * several native tool calls in one reply are never silently truncated to the
    first one.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.base import LLMResponse, ModelOrigin, new_request_id
from ctf_harness.llm.gateway import Gateway
from ctf_harness.models.run import RunStatus, StopCode
from ctf_harness.verify.flag_validator import LocalFlagValidator


class ScriptedClient:
    """A client that returns a fixed list of replies and records every request."""

    origin = ModelOrigin.TEST
    backend_name = "scripted"

    def __init__(self, replies: list[LLMResponse]):
        self.replies = replies
        self.requests: list[list[dict]] = []

    def generate(self, messages, tools, model_config) -> LLMResponse:
        self.requests.append([dict(m) for m in messages])
        index = min(len(self.requests) - 1, len(self.replies) - 1)
        return self.replies[index]


def _reply(text: str = "", tool_calls: list[dict] | None = None,
           finish_reason: str = "stop") -> LLMResponse:
    return LLMResponse(text=text, tool_calls=tool_calls or [], finish_reason=finish_reason,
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
        encoding="utf-8",
    )
    validators = tmp_path / "validators"
    validators.mkdir()
    (validators / "registry.yaml").write_text(
        "validators:\n  local:unit: unit.flag.json\n", encoding="utf-8")
    (validators / "unit.flag.json").write_text(json.dumps({
        "salt": "s", "digest": "0" * 64}), encoding="utf-8")
    return LocalChallengeAdapter(validators_root=validators).load(root), validators


def _events(result, name):
    return [e for e in result.events if e.event_type.value == name]


@pytest.mark.p1
def test_a_text_only_reply_is_diagnosed_and_the_next_request_carries_it(challenge):
    """T04: the repair request must contain the previous diagnostic."""
    loaded, validators = challenge
    client = ScriptedClient([
        _reply(text="我先看看页面内容，稍后再试。"),
        _reply(text=json.dumps({"kind": "tool_call", "tool_name": "workspace.read",
                                "arguments": {"path": "attachments/note.txt"}})),
        _reply(text=json.dumps({"kind": "finish", "status": "abort"})),
    ])
    result = Orchestrator(settings=Settings.load(),
                          local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6)

    assert len(client.requests) >= 2
    second_request = client.requests[1]
    sent = json.dumps(second_request, ensure_ascii=False)
    assert "no_action" in sent, "the repair request must name the diagnostic"
    assert "动作协议错误" in sent
    invalid = _events(result, "action.invalid")
    assert invalid and invalid[0].data["error_type"] == "no_action"
    assert invalid[0].data["response_artifact_ref"].startswith("artifact://sha256/")


@pytest.mark.p1
def test_three_invalid_replies_mean_three_requests_and_no_execution(challenge):
    """T05: bounded repairs, zero tool executions, every raw reply readable."""
    loaded, validators = challenge
    client = ScriptedClient([_reply(text="still not json")])
    result = Orchestrator(settings=Settings.load(),
                          local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6)

    assert len(client.requests) == 3
    assert result.state.status is RunStatus.STOPPED
    assert result.state.stop_code is StopCode.INVALID_ACTION_LIMIT
    assert not _events(result, "tool.started")
    invalid = _events(result, "action.invalid")
    assert len(invalid) == 3
    refs = [e.data["response_artifact_ref"] for e in invalid]
    assert len(set(refs)) == 3, "each attempt keeps its own raw reply"
    for ref in refs:
        blob = (result.run_dir / "artifacts" / "sha256" / ref.rsplit("/", 1)[-1]).read_text(encoding="utf-8")
        assert "still not json" in blob


@pytest.mark.p1
def test_several_native_calls_are_never_silently_truncated(challenge):
    """T06: one action per turn; all calls get an explicit answer."""
    loaded, validators = challenge
    calls = [
        {"id": "c1", "type": "function", "function": {"name": "workspace.read",
                                                     "arguments": json.dumps({"path": "a.txt"})}},
        {"id": "c2", "type": "function", "function": {"name": "workspace.read",
                                                     "arguments": json.dumps({"path": "b.txt"})}},
    ]
    client = ScriptedClient([
        _reply(tool_calls=calls),
        _reply(tool_calls=[calls[0]]),
        _reply(text=json.dumps({"kind": "finish", "status": "abort"})),
    ])
    result = Orchestrator(settings=Settings.load(),
                          local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6)

    invalid = _events(result, "action.invalid")
    assert invalid and invalid[0].data["error_type"] == "multiple_actions"
    started = _events(result, "tool.started")
    assert len(started) == 1, "only the single accepted call may execute"


@pytest.mark.p1
def test_a_valid_action_is_recorded_as_validated(challenge):
    loaded, validators = challenge
    client = ScriptedClient([
        _reply(tool_calls=[{"id": "c1", "type": "function", "function": {
            "name": "workspace.read", "arguments": json.dumps({"path": "attachments/note.txt"})}}]),
        _reply(text=json.dumps({"kind": "finish", "status": "abort"})),
    ])
    result = Orchestrator(settings=Settings.load(),
                          local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6)
    validated = _events(result, "action.validated")
    assert validated and validated[0].data["parse_status"] == "ok"
    assert validated[0].data["response_artifact_ref"].startswith("artifact://sha256/")


@pytest.mark.p1
def test_an_empty_reply_gets_its_own_diagnostic(challenge):
    """An empty answer is not the same fault as an unparsable one."""
    loaded, validators = challenge
    client = ScriptedClient([_reply(text="")])
    result = Orchestrator(settings=Settings.load(),
                          local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6)
    invalid = [e for e in result.events if e.event_type.value == "action.invalid"]
    assert invalid and invalid[0].data["error_type"] == "empty_response"


@pytest.mark.p1
def test_the_turn_and_request_lifecycle_is_recorded(challenge):
    """W0: the turn, the request and its settlement are separate facts."""
    loaded, validators = challenge
    client = ScriptedClient([
        _reply(text=json.dumps({"kind": "tool_call", "tool_name": "workspace.read",
                                "arguments": {"path": "attachments/a.txt"}})),
    ])
    result = Orchestrator(settings=Settings.load(),
                          local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6)
    kinds = [e.event_type.value for e in result.events]
    assert "turn.started" in kinds and "turn.completed" in kinds
    assert "request.admitted" in kinds and "request.settled" in kinds
    admitted = [e for e in result.events if e.event_type.value == "request.admitted"]
    assert admitted and admitted[0].data["estimated_input"] > 0
    settled = [e for e in result.events if e.event_type.value == "request.settled"]
    assert settled and settled[0].data["usage_source"]


@pytest.mark.p1
def test_three_empty_replies_are_an_infrastructure_failure(challenge):
    """An empty upstream reply is not a protocol violation of the model."""
    loaded, validators = challenge
    client = ScriptedClient([_reply(text="")])
    result = Orchestrator(settings=Settings.load(),
                          local_validator=LocalFlagValidator(validators_root=validators)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6)
    assert result.state.status is RunStatus.EXHAUSTED
    assert result.state.stop_code is StopCode.EMPTY_RESPONSE
    assert not _events(result, "tool.started")
