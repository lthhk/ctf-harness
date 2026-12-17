"""The thinking chain's memory channels were declared and never written.

`recent_observations`, `open_questions` and `plan_index` were zero in every
run, and `verified_facts` had filled up with hints, probe outcomes and one
mis-parsed server banner. A run that cannot remember what it saw has to
re-derive it from a history that gets compacted.
"""
from __future__ import annotations

from ctf_harness.core.context_manager import ContextManager
from ctf_harness.core.web_recon import extract_credentials
from ctf_harness.models.run import RunState

CHALLENGE = {"title": "T", "network_profile": "authorized_remote",
             "description": "d", "categories": ["web"]}
REFS = ["artifact://sha256/" + "a" * 64]


def _ctx() -> tuple[ContextManager, RunState]:
    state = RunState(run_id="R-test")
    ctx = ContextManager()
    ctx.start(state, CHALLENGE)
    return ctx, state


# ---------- verified facts ----------
def test_a_hint_is_not_a_fact():
    ctx, state = _ctx()
    ctx.add_fact(state, "blind_sqli_hint: 按位二分…", REFS)
    ctx.add_fact(state, "下一步该做什么（来自最近一次观察）：sql_hint: …", REFS)
    ctx.add_fact(state, "请改用另一个用户名重新注册。", REFS)
    assert state.context.verified_facts == []


def test_what_the_target_said_is_a_fact():
    ctx, state = _ctx()
    ctx.add_fact(state, "HTML 表单: POST /login，字段 [name=username type=text]", REFS)
    assert len(state.context.verified_facts) == 1
    assert state.context.verified_facts[0].fact_id == "F-001"


def test_a_fact_without_evidence_is_not_recorded():
    ctx, state = _ctx()
    ctx.add_fact(state, "HTML 表单: POST /login", [])
    assert state.context.verified_facts == []


def test_a_fact_can_be_superseded():
    ctx, state = _ctx()
    ctx.add_fact(state, "入口需要 basic_auth", REFS)
    assert ctx.supersede_fact(state, "F-001", "入口接受 basic_auth 且已认证", REFS) is True
    assert state.context.verified_facts[0].statement == "入口接受 basic_auth 且已认证"
    assert ctx.supersede_fact(state, "F-999", "x", REFS) is False


# ---------- observations / questions / pins ----------
def test_recent_observations_are_bounded_and_deduplicated():
    ctx, state = _ctx()
    for i in range(8):
        ctx.add_observation(state, f"web.request exit=200 :: page {i}")
    ctx.add_observation(state, "web.request exit=200 :: page 7")
    assert len(state.context.recent_observations) == 5
    assert state.context.recent_observations[-1] == "web.request exit=200 :: page 7"


def test_open_questions_are_bounded_and_deduplicated():
    ctx, state = _ctx()
    for i in range(9):
        ctx.add_question(state, f"问题 {i}")
    ctx.add_question(state, "问题 8")
    assert len(state.context.open_questions) == 6
    assert state.context.open_questions.count("问题 8") == 1


def test_a_pin_survives_a_projection():
    ctx, state = _ctx()
    ctx.add_pin(state, text="脚本输出的值：fDGn2A6G", evidence_refs=REFS)
    projected = ctx.assemble(state, CHALLENGE, tools=[])
    state_block = [m["content"] for m in projected if m["content"].startswith("# 当前状态")][0]
    assert "钉住的证据" in state_block and "fDGn2A6G" in state_block


def test_pins_are_bounded():
    ctx, state = _ctx()
    for i in range(12):
        ctx.add_pin(state, text=f"pin {i}")
    assert len(state.context.pins) == 8


# ---------- plan ----------
def test_the_plan_only_moves_forward():
    ctx, state = _ctx()
    state.context.plan = ["recon", "auth", "enumerate", "exploit", "extract"]
    ctx.advance_plan(state, 2)
    ctx.advance_plan(state, 1)
    assert state.context.plan_index == 2
    ctx.advance_plan(state, 99)
    assert state.context.plan_index == 4


def test_the_state_block_marks_the_current_phase():
    ctx, state = _ctx()
    state.context.plan = ["recon: a", "auth: b", "enumerate: c"]
    ctx.advance_plan(state, 1)
    projected = ctx.assemble(state, CHALLENGE, tools=[])
    block = [m["content"] for m in projected if m["content"].startswith("# 当前状态")][0]
    assert "- [x] recon: a" in block
    assert "- [>] auth: b" in block
    assert "- [ ] enumerate: c" in block


# ---------- credential extraction ----------
def test_a_server_banner_is_not_a_credential():
    page = ("Unauthorized ... Either you supplied the wrong credentials (e.g., bad password), "
            "or your browser doesn't understand how to supply the credentials required. "
            "Apache/2.4.66 (Ubuntu) Server at natas17.natas.labs.overthewire.org Port 80")
    assert extract_credentials(page) == []


def test_a_displayed_credential_is_still_found():
    assert extract_credentials("username: natas16, password: Xm6XEeRN3zsGjRDqBPmuqAVV65k7e3Gb") == [
        ("natas16", "Xm6XEeRN3zsGjRDqBPmuqAVV65k7e3Gb")]
