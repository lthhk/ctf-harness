"""A repair turn asks for one action, now.

A model that thinks at length again on the repair turn burns the whole output
budget on reasoning and ends the turn with no action at all - three times in a
row and the run is over.  The repair therefore runs without thinking.
"""
from __future__ import annotations

import json
from pathlib import Path

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.tool import ToolCall


class RecordingClient(MockLLMClient):
    """Records the sampling each attempt was made with."""

    def __init__(self):
        super().__init__()
        self.seen: list[dict] = []

    def generate(self, messages, tools, model_config):  # noqa: ANN001, ANN201
        from ctf_harness.llm.base import LLMResponse

        self.seen.append(dict(model_config))
        if len(self.seen) == 1:
            # The model only thought and never said what to do.
            return LLMResponse(text="我先想想……", tool_calls=[], request_id="req-1",
                               input_tokens=10, output_tokens=5, usage_source="reported",
                               finish_reason="stop")
        action = {"kind": "tool_call", "tool_name": "finish",
                  "arguments": {"status": "abort", "summary": "done"}}
        return LLMResponse(text=json.dumps(action), tool_calls=[], request_id="req-2",
                           input_tokens=10, output_tokens=5, usage_source="reported",
                           finish_reason="stop")


def test_the_repair_turn_turns_thinking_off(tmp_path: Path):
    settings = Settings.load()
    settings.home = tmp_path
    loaded = LocalChallengeAdapter(validators_root=settings.validators_root).load(
        PROJECT_ROOT / "challs" / "proto-gcd")
    client = RecordingClient()
    client.set_actions([{"kind": "finish", "status": "abort", "summary": "x"}])
    orch = Orchestrator(settings=settings)
    orch.solve(loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=5)
    assert len(client.seen) >= 2, "the turn had to be repaired"
    assert client.seen[0].get("thinking") is True
    assert client.seen[1].get("thinking") is False
