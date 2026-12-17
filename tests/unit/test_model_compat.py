"""Model compatibility tests via MockLLMClient (design doc §12.4).

These test the harness's handling of action formats, not a specific real backend.
Real cloud/CTFd combos require manual validation with credentials.
"""
import pytest

from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.base import LLMResponse
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.tools.schema import parse_action, parse_response


@pytest.mark.compat
def test_single_tool_call():
    client = MockLLMClient()
    client.set_actions([{"kind": "tool_call", "goal": "g", "tool_name": "workspace.list", "arguments": {}}])
    g = Gateway(client, {})
    action = parse_response(g.generate([{"role": "user", "content": "x"}], [], {}))
    assert action.kind == "tool_call" and action.tool_name == "workspace.list"


@pytest.mark.compat
def test_multi_turn_sequence():
    client = MockLLMClient()
    client.set_actions([
        {"kind": "tool_call", "goal": "1", "tool_name": "workspace.list", "arguments": {}},
        {"kind": "tool_call", "goal": "2", "tool_name": "workspace.read", "arguments": {"path": "x"}},
        {"kind": "finish", "status": "candidate_found", "candidate_flag": "flag{x}"},
    ])
    g = Gateway(client, {})
    kinds = [parse_response(g.generate([], [], {})).kind for _ in range(3)]
    assert kinds == ["tool_call", "tool_call", "finish"]


@pytest.mark.compat
def test_openai_style_tool_call_mapping():
    client = MockLLMClient()
    client.set_actions([])
    client.generate = lambda messages, tools, model_config: LLMResponse(
        text="",
        tool_calls=[
            {"function": {"name": "workspace.list", "arguments": "{}"}}
        ],
    )
    action = parse_response(Gateway(client, {}).generate([], [], {}))
    assert action.kind == "tool_call"
    assert action.tool_name == "workspace.list"
    assert action.arguments == {}


@pytest.mark.compat
def test_strict_schema_output():
    with pytest.raises(Exception):
        parse_action('{"kind":"tool_call","tool_name":"x","arguments":{},"unknown_extra":1}')


@pytest.mark.compat
def test_thinking_flag_is_config_passed():
    from ctf_harness.config import Settings
    s = Settings.load()
    assert s.model_sampling(thinking=True)["temperature"] == 0.6
    assert s.model_sampling(thinking=True)["top_p"] == 0.95
    assert s.model_sampling(thinking=False)["temperature"] == 0.3
    assert s.model_sampling(thinking=False)["top_p"] == 0.8
    assert s.model_sampling(thinking=True)["top_k"] == 20


@pytest.mark.compat
def test_input_budget_not_hardcoded():
    """The budget is the configured window minus the output cap and the reserves."""
    from ctf_harness.config import Settings
    s = Settings.load()
    cfg = s.model_config()
    ctx = cfg.get("context", {}) or {}
    max_len = int(ctx.get("max_model_len", 32768))
    reserve = int(ctx.get("reserve_system_tokens", 1024))
    margin = int(ctx.get("safety_margin", 512))
    output = s.output_limit()
    expected = max_len - output - reserve - margin
    assert s.input_budget() == expected
    # It must follow the configuration, not a constant baked into the code.
    assert expected != 28000


@pytest.mark.p1
def test_the_gateway_and_the_orchestrator_share_one_resolved_config(monkeypatch):
    """The configuration is resolved once; the backend fields stay intact."""
    from ctf_harness.config import Settings
    from ctf_harness.llm.gateway import Gateway

    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    settings = Settings.load()
    effective = settings.build_effective_config(thinking=True)
    model_cfg = dict(settings.model_config(None))
    model_cfg.update({key: value for key, value in effective.to_dict().items()
                      if key in ("model_id", "max_output_tokens", "thinking", "sampling",
                                 "request_timeout", "retries", "model_revision",
                                 "tokenizer_revision", "quantization")})
    gateway = Gateway.build(model_cfg, mock=False, settings=settings)
    # The endpoint still comes from the model config ...
    assert "base_url_env" in gateway.config
    # ... while the resolved values win.
    assert gateway.config["thinking"] is True
    assert gateway.config["model_id"] == effective.model_id
