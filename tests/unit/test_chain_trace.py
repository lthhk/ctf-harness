"""The chain has to be able to show what it did.

A claim about the chain ("evidence first, memory written, hints capped") is
only checkable if the run records it. These events are what `ctf-harness chain`
reads back.
"""
from __future__ import annotations

import json
from pathlib import Path

from ctf_harness.core.events import EventLog
from ctf_harness.models.events import EventType
from ctf_harness.report.chain import build_report


def _write_chain_events(path: Path) -> None:
    log = EventLog(path, "R-test")
    log.append(EventType.assistant_message, {"turn_id": "T-001", "preview": "web.request(...)"})
    log.append(EventType.chain_observation, {
        "tool": "web.request", "action_sig": "web.request:POST",
        "evidence_chars": 840, "hint_chars": 400, "header_chars": 70,
        "hint_keys": ["time_blind_sqli_hint", "sql_quote_hint"],
        "hint_keys_dropped": ["post_method_hint"], "hint_keys_filtered": [],
        "evidence_refs": ["artifact://sha256/" + "a" * 64], "pinned": 0})
    log.append(EventType.chain_memory, {
        "recent_observations": 1, "open_questions": 0, "verified_facts": 2,
        "pins": 0, "plan_index": 1, "failure_memory": 3})
    log.append(EventType.chain_projection, {
        "messages": 22, "projection": {"estimated_tokens": 7091},
        "pins_in_state": 0, "state_block_chars": 1200, "stubbed_observations": 2})


def test_the_three_chain_events_exist():
    for name in ("chain.observation", "chain.memory", "chain.projection"):
        assert EventType(name).value == name


def test_a_report_reads_the_chain_back(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    _write_chain_events(path)
    report = build_report(tmp_path)
    assert "观察预算分配" in report
    assert "证据 840" in report and "提示 400" in report
    assert "time_blind_sqli_hint" in report
    assert "post_method_hint" in report          # the dropped one is named
    assert "状态块字符数" in report
    assert "最近观察 1 条" in report


def test_a_report_on_a_run_without_chain_events_still_works(tmp_path: Path):
    log = EventLog(tmp_path / "events.jsonl", "R-test")
    log.append(EventType.run_created, {})
    report = build_report(tmp_path)
    assert "链路报告" in report


def test_a_truncated_tail_does_not_break_the_report(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    _write_chain_events(path)
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"seq": 99, "event_type": "chain.observ')
    assert "链路报告" in build_report(tmp_path)
