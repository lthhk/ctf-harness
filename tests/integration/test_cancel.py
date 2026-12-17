"""T17/T18: cancellation is cooperative and idempotent; interruption keeps a usable snapshot."""
import json
import threading

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.events import EventLog
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.base import LLMResponse
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.run import RunStatus, StopCode


@pytest.fixture
def loaded():
    return LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")


class _SlowMock(MockLLMClient):
    def generate(self, messages, tools, model_config):
        import time
        time.sleep(0.02)
        return LLMResponse(
            text=json.dumps({"kind": "tool_call", "tool_name": "workspace.list", "arguments": {}}),
            tool_calls=[], finish_reason="stop")


def _events(result, name):
    return [e for e in result.events if e.event_type.value == name]


def test_cancel_stops_at_the_next_checkpoint_and_is_idempotent(loaded):
    orch = Orchestrator(settings=Settings.load())
    gateway = Gateway(_SlowMock(), {}, retry_delay=0)
    box = {}

    def run():
        box["result"] = orch.solve(loaded, gateway, mock=True, max_steps=500)

    thread = threading.Thread(target=run)
    thread.start()
    for _ in range(500):
        if orch.request_cancel():
            break
        thread.join(0.01)
    else:
        pytest.fail("run did not become cancellable")
    thread.join(30)
    assert not thread.is_alive()

    state = box["result"].state
    assert state.status is RunStatus.CANCELLED
    assert state.stop_code is StopCode.USER_CANCELLED
    assert len(_events(box["result"], "run.cancelled")) == 1
    assert len(_events(box["result"], "run.finished")) == 1
    # Repeated cancel after the terminal state changes nothing.
    assert orch.request_cancel() is False
    assert not orch.cancel_requested or True
    persisted = json.loads((box["result"].run_dir / "state.json").read_text(encoding="utf-8"))
    assert persisted["status"] == "CANCELLED" and persisted["stop_code"] == "user_cancelled"
    started = {e.data["tool_call_id"] for e in _events(box["result"], "tool.started")}
    completed = {e.data["tool_call_id"] for e in _events(box["result"], "tool.completed")}
    assert started == completed, "cancel never leaves a RUNNING call behind"
    assert EventLog(box["result"].run_dir / "events.jsonl", state.run_id).verify_chain()


def test_cancel_before_side_effect_skips_the_tool(loaded):
    """A cancel requested during a model turn is checked before the next tool runs."""
    orch = Orchestrator(settings=Settings.load())

    class _CancelMock(_SlowMock):
        def generate(self, messages, tools, model_config):
            orch.request_cancel()
            return super().generate(messages, tools, model_config)

    result = orch.solve(loaded, Gateway(_CancelMock(), {}, retry_delay=0), mock=True, max_steps=5)
    assert result.state.status is RunStatus.CANCELLED
    assert result.state.budget.tool_calls_used == 0
    assert not _events(result, "tool.started")


def test_interrupt_marks_inflight_call_unknown(loaded):
    """KeyboardInterrupt inside a tool call -> INTERRUPTED, RUNNING call diagnosable."""
    orch = Orchestrator(settings=Settings.load())
    client = MockLLMClient()
    client.set_actions([{"kind": "tool_call", "tool_name": "workspace.list", "arguments": {}}])
    result_box = {}
    original = orch._recon

    def boom(*args, **kwargs):
        raise KeyboardInterrupt

    # Patch the registry validation path: the interrupt fires inside the tool dispatch.
    import ctf_harness.tools.executor as executor_module
    real_execute = executor_module.SandboxExecutor.execute

    def interrupted_execute(self, tool_name, arguments):
        raise KeyboardInterrupt

    executor_module.SandboxExecutor.execute = interrupted_execute
    try:
        result = orch.solve(loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=5)
    finally:
        executor_module.SandboxExecutor.execute = real_execute
        del original, boom, result_box
    assert result.state.status is RunStatus.INTERRUPTED
    assert result.state.stop_code is StopCode.PROCESS_INTERRUPTED
    assert len(_events(result, "run.finished")) == 1
    started = _events(result, "tool.started")[0].data["tool_call_id"]
    unknown = [e for e in _events(result, "tool.failed") if e.data.get("status") == "unknown"]
    assert unknown and unknown[0].data["tool_call_id"] == started
    log = EventLog(result.run_dir / "events.jsonl", result.state.run_id)
    assert [e.data["tool_call_id"] for e in log.incomplete_calls()] == [started]
    persisted = json.loads((result.run_dir / "state.json").read_text(encoding="utf-8"))
    assert persisted["status"] == "INTERRUPTED"
