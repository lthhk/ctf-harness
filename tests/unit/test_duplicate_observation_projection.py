"""Re-fetching the same page must not re-send the same bytes every turn.

A 14B model re-requests the same URL a lot. Every copy costs input tokens on
every later turn and hides the fact that nothing changed, so the projection
keeps the newest copy and points the older ones at it.
"""
from __future__ import annotations

from ctf_harness.core.context_manager import ContextManager
from ctf_harness.models.run import RunState

REF = "artifact://sha256/" + "a" * 64


def _state_with(observations: list[tuple[str, str, str]]) -> RunState:
    state = RunState(run_id="R-test")
    ctx = ContextManager()
    ctx.start(state, {"title": "T", "network_profile": "authorized_remote",
                      "description": "d", "categories": ["web"]})
    for index, (tool, ref, body) in enumerate(observations, start=1):
        ctx.add_tool_exchange(
            state,
            type("A", (), {"tool_name": tool, "arguments": {"url": "http://t/"},
                           "hypothesis_id": None})(),
            body,
            [ref],
            observation=type("O", (), {"source_kind": "target_response",
                                       "execution_status": "ok", "http_status": 200,
                                       "exit_code": 200, "truncated": False,
                                       "observation_id": f"OBS-{index:04d}"})(),
        )
    return state


def _project(state: RunState) -> list[dict]:
    ctx = ContextManager()
    return ctx.assemble(state, {"title": "T", "network_profile": "authorized_remote",
                               "description": "d", "categories": ["web"]}, tools=[])


def test_identical_observations_collapse_to_the_newest():
    body = "This user exists. " * 40
    state = _state_with([
        ("web.request", REF, body),
        ("web.request", REF, body),
        ("web.request", REF, body),
    ])
    projected = _project(state)
    texts = [m.get("content", "") for m in projected if m.get("role") == "tool"]
    assert sum(1 for t in texts if t.startswith("[重复观察]")) == 2
    assert sum(1 for t in texts if body in t) == 1
    # The pointer names the observation that still carries the content.
    assert "OBS-0003" in texts[0]


def test_different_observations_are_all_kept():
    state = _state_with([
        ("web.request", REF, "page one"),
        ("web.request", "artifact://sha256/" + "b" * 64, "page two"),
    ])
    projected = _project(state)
    texts = [m.get("content", "") for m in projected if m.get("role") == "tool"]
    assert not any(t.startswith("[重复观察]") for t in texts)
    assert any("page one" in t for t in texts) and any("page two" in t for t in texts)


def test_an_observation_without_an_artifact_is_never_deduplicated():
    state = RunState(run_id="R-test")
    ctx = ContextManager()
    ctx.start(state, {"title": "T", "network_profile": "authorized_remote",
                      "description": "d", "categories": ["web"]})
    for _ in range(2):
        ctx.add_tool_exchange(
            state,
            type("A", (), {"tool_name": "workspace.write", "arguments": {},
                           "hypothesis_id": None})(),
            "written: blind.py (10 chars)", [],
        )
    projected = _project(state)
    texts = [m.get("content", "") for m in projected if m.get("role") == "tool"]
    assert not any(t.startswith("[重复观察]") for t in texts)


def test_a_refetched_page_with_a_new_date_header_still_collapses():
    """The body differs (Date:, observation id) but the artifact ref does not."""
    state = RunState(run_id="R-test")
    ctx = ContextManager()
    ctx.start(state, {"title": "T", "network_profile": "authorized_remote",
                      "description": "d", "categories": ["web"]})
    for index, date in enumerate(("Thu, 03 Dec 2026 17:24:35 GMT",
                                  "Thu, 03 Dec 2026 17:31:02 GMT"), start=1):
        ctx.add_tool_exchange(
            state,
            type("A", (), {"tool_name": "web.request", "arguments": {},
                           "hypothesis_id": None})(),
            f"HTTP 200 GET http://t/\nDate: {date}\n\n<html>same page</html>",
            [REF],
            observation=type("O", (), {"source_kind": "target_response",
                                       "execution_status": "ok", "http_status": 200,
                                       "exit_code": 200, "truncated": False,
                                       "observation_id": f"OBS-{index:04d}"})(),
        )
    projected = _project(state)
    texts = [m.get("content", "") for m in projected if m.get("role") == "tool"]
    assert sum(1 for t in texts if t.startswith("[重复观察]")) == 1
    assert sum(1 for t in texts if "same page" in t) == 1
