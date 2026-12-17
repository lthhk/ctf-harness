"""P0/P2: resume semantics — RUNNING without COMPLETED becomes UNKNOWN (§4.10.3)."""
import pytest

from ctf_harness.core.events import EventLog
from ctf_harness.models.events import EventType


@pytest.mark.p2
def test_incomplete_calls_detected(tmp_path):
    log = EventLog(tmp_path / "events.jsonl", "R-1")
    log.append(EventType.run_created, {"x": 1})
    log.append(EventType.tool_started, {"tool_call_id": "TC-001"}, call_state="RUNNING")
    log.append(EventType.tool_completed, {"tool_call_id": "TC-001"}, call_state="COMPLETED")
    log.append(EventType.tool_started, {"tool_call_id": "TC-003"}, call_state="RUNNING")
    incomplete = log.incomplete_calls()
    ids = [e.data["tool_call_id"] for e in incomplete]
    assert ids == ["TC-003"]
    assert log.verify_chain()


@pytest.mark.p2
def test_hash_chain_detects_tampering(tmp_path):
    log = EventLog(tmp_path / "events.jsonl", "R-1")
    log.append(EventType.run_created, {"x": 1})
    log.append(EventType.tool_completed, {"tool_call_id": "TC-001"}, call_state="COMPLETED")
    assert log.verify_chain()
    raw = (tmp_path / "events.jsonl").read_text(encoding="utf-8")
    # model_dump_json() is compact -> '"x":1' (no spaces)
    assert '"x":1' in raw
    raw = raw.replace('"x":1', '"x":2', 1)
    (tmp_path / "events.jsonl").write_text(raw, encoding="utf-8")
    assert not log.verify_chain()
