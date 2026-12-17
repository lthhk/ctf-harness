"""T11, T12: context projection and compaction (design doc §6)."""
import json

from ctf_harness.config import Settings
from ctf_harness.core.context_manager import (
    LONG_OUTPUT_PREVIEW_CHARS, RECENT_GROUPS, ContextManager, estimate_tokens,
)
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.base import BackendError
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.run import RunState


class _Action:
    def __init__(self, tool_name="sandbox.exec", arguments=None, hypothesis_id=None):
        self.tool_name = tool_name
        self.arguments = arguments or {"argv": ["echo", "x"]}
        self.hypothesis_id = hypothesis_id


CHALLENGE = {"title": "Unit", "description": "find the flag", "categories": [], "network_profile": "offline"}


def _state():
    return RunState(run_id="R-ctx")


def _groups(projected):
    """(assistant tool_call id, tool result id) pairs in projection order."""
    pairs = []
    for m in projected:
        if m.get("tool_calls"):
            pairs.append(m["tool_calls"][0]["id"])
        elif m.get("role") == "tool":
            pairs.append(m.get("tool_call_id"))
    return pairs


# ---------- T11: knowledge and tool feedback coexist, latest observation survives ----------
def test_t11_knowledge_and_latest_observation_are_separate_messages():
    state = _state()
    ctx = ContextManager(input_budget=50000)
    ctx.assemble(state, CHALLENGE, tools=[])
    ctx.add_knowledge(state, "knowledge/crypto/rsa.md", "RSA: n = p*q")
    for i in range(5):
        ctx.add_tool_exchange(state, _Action(arguments={"argv": ["echo", str(i)]}), f"result-{i}", ["artifact:///a"])
    ctx.add_knowledge(state, "knowledge/crypto/rsa.md", "RSA: e, d inverse")

    projected = ctx.assemble(state, CHALLENGE, tools=[])
    texts = [m["content"] for m in projected]
    # Every observation is still present; none was overwritten by a knowledge snippet.
    for i in range(5):
        assert any(f"result-{i}" in t for t in texts), f"observation {i} lost"
    # The tool message carries the artifact reference as a field, not only as text.
    tool_messages = [m for m in state.context.messages if m.role == "tool"]
    assert tool_messages and all(m.artifact_refs == ["artifact:///a"] for m in tool_messages)
    assert sum(1 for t in texts if "参考资料" in t) == 2
    # Knowledge is droppable reference material; observations are not.
    knowledge = [m for m in state.context.messages if m.droppable]
    assert len(knowledge) == 2 and all(m.role == "user" for m in knowledge)
    assert not any(m.droppable for m in state.context.messages if m.role == "tool")


def test_t11_projection_order_is_system_task_state_then_groups():
    state = _state()
    ctx = ContextManager(input_budget=50000)
    ctx.add_tool_exchange(state, _Action(), "r", [])
    projected = ctx.assemble(state, CHALLENGE, tools=[], todos=[{"status": "pending", "text": "try rsa"}],
                             notes=[{"text": "n is 2048-bit"}])
    roles = [m["role"] for m in projected]
    assert roles[0] == "system" and roles[-2:] == ["assistant", "tool"]
    system_text = "".join(m["content"] for m in projected if m["role"] == "system")
    assert "# 任务" in system_text and "# 当前状态" in system_text and "Todo 与 Notes" in system_text
    assert "try rsa" in system_text and "n is 2048-bit" in system_text
    # The challenge description is never replaced by history.
    assert "find the flag" in system_text


# ---------- T12: compaction keeps groups whole and source refs readable ----------
def test_t12_nothing_is_compacted_below_the_soft_trigger():
    state = _state()
    ctx = ContextManager(input_budget=50000)
    ctx.assemble(state, CHALLENGE, tools=[])
    for i in range(30):
        ctx.add_tool_exchange(state, _Action(arguments={"argv": ["echo", str(i)]}), f"out-{i}", [])
    ctx.assemble(state, CHALLENGE, tools=[])
    assert ctx.last_compaction is None
    assert state.context.projection.overflow is False
    assert not any(m.compacted for m in state.context.messages)


def test_t12_long_output_becomes_preview_with_artifact_ref():
    state = _state()
    ctx = ContextManager(input_budget=50000)
    ctx.assemble(state, CHALLENGE, tools=[])
    long_text = "A" * 5000 + " [artifact artifact:///run/out.txt]"
    ctx.add_tool_exchange(state, _Action(), long_text, ["artifact:///run/out.txt"])
    assert ctx.assemble(state, CHALLENGE, tools=[]) and ctx.last_compaction is None
    # Force the trigger with a small budget: only the long output is shortened.
    ctx.input_budget = 1500
    projected = ctx.assemble(state, CHALLENGE, tools=[])
    assert ctx.last_compaction["method"] == "preview_long_output"
    tool_msg = next(m for m in projected if m["role"] == "tool")
    assert "artifact:///run/out.txt" in tool_msg["content"]
    assert len(tool_msg["content"]) < LONG_OUTPUT_PREVIEW_CHARS + 200
    # The original is still in history, recoverable through the history index.
    original = [m for m in state.context.messages if m.role == "tool"][0]
    assert "A" * 5000 in original.content


def test_t12_compaction_summarizes_old_groups_without_splitting_calls():
    state = _state()
    ctx = ContextManager(input_budget=5000)
    ctx.assemble(state, CHALLENGE, tools=[])
    for i in range(16):
        ctx.add_tool_exchange(state, _Action(arguments={"argv": ["echo", str(i)]}), f"observation {i} " + "x" * 700, [])
    seen_prompts = []

    def summarizer(text):
        seen_prompts.append(text)
        return "摘要：依次执行了 12 个命令。"

    projected = ctx.assemble(state, CHALLENGE, tools=[], summarizer=summarizer)
    report = ctx.last_compaction
    assert report["method"] == "summary_model" and report["after_tokens"] <= report["before_tokens"]
    # The summarizer received the old groups' content, not the latest ones.
    assert "observation 0" in seen_prompts[0] and "observation 11" in seen_prompts[0]
    assert "observation 12" not in seen_prompts[0], "a recent group was summarized"
    # Recent groups stay verbatim and whole: each kept call is followed by its own result.
    pairs = _groups(projected)
    calls, results = pairs[0::2], pairs[1::2]
    assert len(calls) == RECENT_GROUPS and calls == results
    assert any("observation 15" in str(m) for m in projected)
    assert not any("observation 11" in str(m) for m in projected)
    assert any("历史摘要" in m["content"] for m in projected if m["role"] == "system")
    # Compacted messages stay in history with their content for re-reading.
    compacted = [m for m in state.context.messages if m.compacted and m.role == "tool"]
    assert len(compacted) == 16 - RECENT_GROUPS
    assert all(m.content for m in compacted)


def test_t12_summarizer_failure_falls_back_to_index_summary():
    state = _state()
    ctx = ContextManager(input_budget=5000)
    ctx.assemble(state, CHALLENGE, tools=[])
    for i in range(16):
        ctx.add_tool_exchange(state, _Action(arguments={"argv": ["echo", str(i)]}), f"observation {i} " + "y" * 700, [])

    def boom(_text):
        raise RuntimeError("backend down")

    projected = ctx.assemble(state, CHALLENGE, tools=[], summarizer=boom)
    assert ctx.last_compaction["method"] == "summary_index"
    summary = next(m for m in projected if "历史摘要" in m["content"])
    assert "observation 0" in summary["content"] and "确定性索引摘要" in summary["content"]


def test_t12_overflow_is_reported_not_silently_truncated():
    state = _state()
    ctx = ContextManager(input_budget=1000)
    ctx.assemble(state, CHALLENGE, tools=[])
    # A user supplement cannot be summarized away or dropped: if it alone exceeds the
    # budget the request is flagged, and the text is still sent whole.
    ctx.add_user_message(state, "U" * 4000)
    projected = ctx.assemble(state, CHALLENGE, tools=[])
    assert state.context.projection.overflow is True
    assert any("U" * 4000 in m["content"] for m in projected)
    assert ctx.last_compaction and ctx.last_compaction["method"].endswith("nothing_to_compact")


def test_t12_estimate_tokens_rule():
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("a") == 1
    assert estimate_tokens("中文") == 2, "one token per CJK character"
    assert estimate_tokens("a中文") == 3
    assert estimate_tokens("") == 0


def test_t12_estimating_keeps_a_margin_reported_usage_does_not():
    ctx = ContextManager(input_budget=10000)
    tools = [{"type": "function", "function": {"name": "x" * 400}}]
    estimated = ctx._effective_budget(tools, None)
    reported = ctx._effective_budget(tools, 1234)
    tool_cost = estimate_tokens(json.dumps(tools))
    assert estimated == int((10000 - tool_cost) * 0.85)
    assert reported == 10000 - tool_cost


def test_t12_repeated_compaction_replaces_the_summary():
    state = _state()
    ctx = ContextManager(input_budget=5000)
    ctx.assemble(state, CHALLENGE, tools=[])
    for i in range(16):
        ctx.add_tool_exchange(state, _Action(arguments={"argv": ["echo", str(i)]}), f"o{i} " + "z" * 700, [])
    ctx.assemble(state, CHALLENGE, tools=[], summarizer=lambda t: "摘要1")
    for i in range(16, 32):
        ctx.add_tool_exchange(state, _Action(arguments={"argv": ["echo", str(i)]}), f"o{i} " + "z" * 700, [])
    projected = ctx.assemble(state, CHALLENGE, tools=[], summarizer=lambda t: "摘要2")
    summaries = [m for m in state.context.messages if m.role == "summary"]
    assert len(summaries) == 2 and summaries[0].compacted and not summaries[1].compacted
    assert sum(1 for m in projected if "历史摘要" in m["content"]) == 1


def test_t12_orchestrator_records_compaction_as_an_event(loaded_smoke):
    client = MockLLMClient()
    client.set_actions([{"kind": "tool_call", "tool_name": "workspace.write",
                          "arguments": {"path": f"n{i}.txt", "content": "w" * 700}} for i in range(16)]
                      + [{"kind": "tool_call", "tool_name": "workspace.list", "arguments": {}} for _ in range(4)]
                      + [{"kind": "finish", "status": "abort", "summary": "done"}])
    gateway = Gateway(client, {}, retry_delay=0)
    orch = Orchestrator(settings=Settings.load())
    original = ContextManager._effective_budget

    def tiny(self, tools, reported):
        return min(original(self, tools, reported), 400)

    ContextManager._effective_budget = tiny
    try:
        result = orch.solve(loaded_smoke, gateway, mock=True, max_steps=12)
    finally:
        ContextManager._effective_budget = original
    events = [e for e in result.events if e.event_type.value == "context.compacted"]
    assert events, "compaction must be visible as an event"
    assert {"method", "before_tokens", "after_tokens", "summary_version"} <= set(events[0].data)
    # Every compaction summary request is a recorded model request with its own purpose.
    calls = [e for e in result.events if e.event_type.value == "model.responded"]
    # The plan names this request purpose "summary"; it counts as usage but never
    # as an action.
    assert any(e.data.get("purpose") == "summary" for e in calls)
    assert all(e.data.get("usage_source") == "estimated" for e in calls)


class _TooLongBackend(MockLLMClient):
    """A backend that refuses the first request as too long, then answers normally."""

    def __init__(self, script_path=None, refuse_times: int = 1):
        super().__init__(script_path)
        self.refuse_times = refuse_times
        self.seen_sizes: list[int] = []

    def generate(self, messages, tools, model_config):
        self.seen_sizes.append(sum(len(str(m.get("content", ""))) for m in messages))
        if self.refuse_times > 0:
            self.refuse_times -= 1
            raise BackendError("context_length_exceeded", False, "maximum context length exceeded")
        return super().generate(messages, tools, model_config)


def test_t12_backend_rejects_the_size_then_the_run_compacts_and_retries(loaded_smoke):
    client = _TooLongBackend(refuse_times=1)
    client.set_actions([{"kind": "tool_call", "tool_name": "workspace.list", "arguments": {}}]
                      + [{"kind": "finish", "status": "abort", "summary": "done"}])
    gateway = Gateway(client, {}, retry_delay=0)
    result = Orchestrator(settings=Settings.load()).solve(loaded_smoke, gateway, mock=True, max_steps=6)
    # The second request was smaller and the run continued instead of failing.
    assert len(client.seen_sizes) >= 2
    compactions = [e for e in result.events if e.event_type.value == "context.compacted"]
    assert any(e.data.get("method") == "backend_reject_compaction" for e in compactions)
    assert result.state.status.value != "FAILED"


def test_t12_backend_rejects_twice_then_the_run_fails_with_the_reason(loaded_smoke):
    client = _TooLongBackend(refuse_times=99)
    client.set_actions([{"kind": "finish", "status": "abort", "summary": "done"}])
    gateway = Gateway(client, {}, retry_delay=0)
    result = Orchestrator(settings=Settings.load()).solve(loaded_smoke, gateway, mock=True, max_steps=6)
    assert result.state.status.value == "FAILED"
    assert "context_length_exceeded" in (result.state.failure_reason or "")
    assert len(client.seen_sizes) == 2, "the retry is bounded to one"
