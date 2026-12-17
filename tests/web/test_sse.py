"""T22, T23: the SSE feed over the persisted events (design doc §11.5).

History, reconnect and live tail all read the same table, so a client that
reconnects with Last-Event-ID gets exactly the events it missed.
"""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from ctf_harness.api.sse import event_lines, heartbeat, stream_events
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.service import RunService

MOCK_SCRIPT = PROJECT_ROOT / "tests" / "fixtures" / "mock_rsa_sequence.jsonl"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CTF_HARNESS_HOME", str(tmp_path))
    from ctf_harness.api.app import create_app

    app = create_app(Settings.load())
    with TestClient(app) as client:
        yield client


def _finished_run(client) -> str:
    service: RunService = client.app.state.service
    task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
    snap, _ = service.create_run(task["task_id"], mock=True, mock_script=MOCK_SCRIPT)
    service.wait(snap["run_id"], timeout=30)
    return snap["run_id"]


def test_event_frame_carries_the_sequence_id():
    frame = event_lines({"seq": 7, "event_type": "tool.started", "data": {"tool": "workspace.list"}})
    assert frame.startswith("id: 7\n")
    assert "event: run_event\n" in frame
    payload = json.loads(frame.split("data: ", 1)[1].strip())
    assert payload["seq"] == 7 and payload["data"]["tool"] == "workspace.list"
    assert frame.endswith("\n\n")


def test_heartbeat_is_a_comment_not_an_event():
    assert heartbeat().startswith(":")
    assert "event:" not in heartbeat()


def test_the_stream_replays_the_whole_history(client):
    run_id = _finished_run(client)
    with client.stream("GET", f"/api/v1/runs/{run_id}/stream") as response:
        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]
        body = "".join(response.iter_text())
    ids = [line.split(":", 1)[1].strip() for line in body.splitlines() if line.startswith("id: ")]
    assert ids, "the stream must deliver the stored events"
    assert [int(i) for i in ids] == sorted(int(i) for i in ids)
    assert int(ids[0]) == 1


def test_resuming_with_last_event_id_delivers_only_what_follows(client):
    run_id = _finished_run(client)
    store, _ = client.app.state.service._store_for(run_id)
    middle = max(1, store.last_seq(run_id) // 2)
    with client.stream("GET", f"/api/v1/runs/{run_id}/stream",
                       headers={"Last-Event-ID": str(middle)}) as response:
        body = "".join(response.iter_text())
    ids = [int(line.split(":", 1)[1].strip()) for line in body.splitlines() if line.startswith("id: ")]
    assert ids and min(ids) == middle + 1
    assert max(ids) == store.last_seq(run_id)


def test_after_seq_matches_last_event_id(client):
    run_id = _finished_run(client)
    store, _ = client.app.state.service._store_for(run_id)
    after = max(1, store.last_seq(run_id) // 2)
    with client.stream("GET", f"/api/v1/runs/{run_id}/stream?after_seq={after}") as response:
        body = "".join(response.iter_text())
    ids = [int(line.split(":", 1)[1].strip()) for line in body.splitlines() if line.startswith("id: ")]
    assert ids and min(ids) == after + 1


def test_the_stream_of_an_unknown_run_is_404(client):
    response = client.get("/api/v1/runs/R-missing/stream")
    assert response.status_code == 404


def test_stream_events_follows_until_the_run_is_terminal():
    """The generator keeps polling while the run is active and stops at the terminal state."""
    events = [{"seq": 1, "event_type": "run.started", "data": {}},
              {"seq": 2, "event_type": "run.finished", "data": {}}]
    state = {"terminal": False, "cursor": 0}

    def fetch(after: int, limit: int):
        page = [e for e in events if e["seq"] > after]
        if page:
            state["cursor"] = page[-1]["seq"]
        return page

    def terminal() -> bool:
        return state["terminal"]

    async def run():
        chunks = []
        async for chunk in stream_events(Settings.load(), fetch, 0, terminal,
                                         poll_interval=0.01, heartbeat_interval=0.01):
            chunks.append(chunk)
            if "run.finished" in chunk:
                state["terminal"] = True
        return chunks

    chunks = asyncio.run(run())
    assert any("id: 1" in chunk for chunk in chunks)
    assert any("id: 2" in chunk for chunk in chunks)
    # A heartbeat keeps the connection alive without being a business event.
    assert any(chunk.startswith(":") for chunk in chunks)
    assert not any("event: run_event" in chunk and chunk.startswith(":") for chunk in chunks)


def test_a_gap_in_the_history_is_filled_by_paging_not_by_skipping(client):
    """The event page after a sequence returns exactly the following events."""
    run_id = _finished_run(client)
    store, _ = client.app.state.service._store_for(run_id)
    seen: list[int] = []
    cursor = 0
    while True:
        page = client.get(f"/api/v1/runs/{run_id}/events?after_seq={cursor}&limit=3").json()
        if not page["items"]:
            break
        for item in page["items"]:
            assert item["seq"] == cursor + 1, "the history must be contiguous"
            seen.append(item["seq"])
            cursor = item["seq"]
    assert seen == list(range(1, store.last_seq(run_id) + 1))
