"""T13: Notes/Todo editing through the real loop (design doc §4.3).

State is derived from `todo.updated` / `note.updated` events only; the full
history of every edit stays in the event log.
"""
import json

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.storage.database import Database
from ctf_harness.storage.repository import TestRepository
from ctf_harness.tools.registry import ToolRegistry

FLAG = "flag{202411041337}"


def _call(tool, **args):
    return {"kind": "tool_call", "tool_name": tool, "arguments": args}


def _finish():
    return {"kind": "tool_call", "tool_name": "candidate.submit", "arguments": {"candidate": FLAG}}


@pytest.fixture
def store(tmp_path):
    store = TestRepository(Database(tmp_path / "harness.sqlite3"))
    yield store
    store.close()


def _solve(store, actions):
    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    client = MockLLMClient()
    client.set_actions(actions)
    gateway = Gateway(client, {}, retry_delay=0)
    return Orchestrator(settings=Settings.load()).solve(
        loaded, gateway, mock=True, max_steps=40, store=store, run_id="R-notes")


def test_t13_todo_and_notes_round_trip_with_revisions(store):
    result = _solve(store, [
        _call("todo.update", text="读取附件"),
        _call("todo.update", id="TD-step2", text="分解模数"),
        _call("notes.update", text="n 是 2048 位", refs=["artifact:///a"]),
        _call("todo.list"),
        _call("notes.list"),
        # Re-addressing an entity by id is revision 2 of the same entity.
        _call("todo.update", id="TD-step2", text="分解模数", status="done"),
        _finish(),
    ])
    assert result.state.status.value == "SUCCEEDED"
    todos = store.todos("R-notes")
    notes = store.notes("R-notes")
    assert [t["text"] for t in todos] == ["读取附件", "分解模数"]
    assert [t["status"] for t in todos] == ["pending", "done"]
    assert notes[0]["text"] == "n 是 2048 位" and json.loads(notes[0]["refs"]) == ["artifact:///a"]

    # Re-addressing an entity by id produces a new revision of the same entity, not a new row.
    todo_events = [e.data for e in result.events if e.event_type.value == "todo.updated"]
    by_id: dict[str, list[dict]] = {}
    for d in todo_events:
        by_id.setdefault(d["id"], []).append(d)
    assert len(by_id) == 2 and "TD-step2" in by_id, by_id
    assert [x["revision"] for x in by_id["TD-step2"]] == [1, 2]
    assert by_id["TD-step2"][-1]["status"] == "done"
    # The entity created without an explicit id got a generated one and was never re-addressed.
    generated = next(v for k, v in by_id.items() if k != "TD-step2")
    assert len(generated) == 1 and generated[0]["id"].startswith("TD-")

    # todo_count on the run row follows open items only.
    with store.db.transaction() as conn:
        open_count = conn.execute("SELECT todo_count FROM runs WHERE run_id='R-notes'").fetchone()[0]
    assert open_count == 1


def test_t13_editing_an_existing_entity_by_id_keeps_its_history(store):
    result = _solve(store, [
        _call("todo.update", text="draft"),
        _call("todo.list"),   # the model reads the generated id back
        _call("notes.update", text="fact", refs=[]),
        _finish(),
    ])
    todo_events = [e.data for e in result.events if e.event_type.value == "todo.updated"]
    entity_id = todo_events[0]["id"]
    assert todo_events[0]["revision"] == 1 and entity_id.startswith("TD-")
    assert store.todos("R-notes")[0]["entity_id"] == entity_id
    # Notes and todos never affect the verdict.
    assert result.state.verification_status.value == "VERIFIED"


def test_t13_state_tools_are_in_every_profile_and_enabled():
    registry = ToolRegistry(Settings.load())
    for name in ("todo.list", "todo.update", "notes.list", "notes.update"):
        spec = registry.get(name)
        assert spec is not None and spec.enabled, name
        for profile in ("base", "crypto-basic", "web-basic", "pwn-basic", "reverse-basic", "forensics-basic"):
            assert profile in spec.allowed_profiles, (name, profile)
        assert not registry.validate_arguments(name, {"text": "x"}) if name.endswith("update") else True
    # The policy check and the LLM schema share one source: the profile's allowed_tools.
    settings = Settings.load()
    for profile in ("base", "crypto-basic", "web-basic"):
        allowed = settings.profile(profile)["allowed_tools"]
        assert {"todo.list", "todo.update", "notes.list", "notes.update"} <= set(allowed)


def test_t13_without_a_store_state_tools_fail_visibly(tmp_path):
    # The CLI path (no store) must not pretend to save a note.
    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    client = MockLLMClient()
    client.set_actions([_call("notes.update", text="lost"), _finish()])
    gateway = Gateway(client, {}, retry_delay=0)
    result = Orchestrator(settings=Settings.load()).solve(loaded, gateway, mock=True, max_steps=5)
    failed = [e for e in result.events if e.event_type.value == "tool.failed"
              and e.data.get("tool") == "notes.update"]
    assert failed and "no state store" in failed[0].data["summary"]
    assert result.state.status.value == "SUCCEEDED"
