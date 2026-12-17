"""Event model with hash chain (design doc §4.8.4, §6.3)."""
from __future__ import annotations

import hashlib
import json

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class EventType(str, Enum):
    run_created = "run.created"
    run_prepared = "run.prepared"
    run_recon_completed = "run.recon.completed"
    tool_started = "tool.started"
    tool_completed = "tool.completed"
    tool_failed = "tool.failed"
    artifact_created = "artifact.created"
    flag_candidate_found = "flag.candidate_found"
    candidate_registered = "candidate.registered"
    transcript_match = "transcript.match"
    hypothesis_updated = "hypothesis.updated"
    run_succeeded = "run.succeeded"
    run_exhausted = "run.exhausted"
    run_failed = "run.failed"
    run_cancelled = "run.cancelled"
    run_started = "run.started"
    run_finished = "run.finished"
    run_stopped = "run.stopped"
    run_interrupted = "run.interrupted"
    model_requested = "model.requested"
    model_responded = "model.responded"
    model_error = "model.error"
    action_invalid = "action.invalid"
    turn_started = "turn.started"
    turn_completed = "turn.completed"
    request_admitted = "request.admitted"
    request_settled = "request.settled"
    action_validated = "action.validated"
    validation_recorded = "validation.recorded"
    user_message = "user.message"
    assistant_message = "assistant.message"
    todo_updated = "todo.updated"
    note_updated = "note.updated"
    context_compacted = "context.compacted"
    progress_assessed = "progress.assessed"
    runtime_status = "runtime.status"
    skill_loaded = "skill.loaded"
    knowledge_retrieved = "knowledge.retrieved"
    experience_injected = "experience.injected"
    # Chain tracing: what the observation was made of, what the run remembered,
    # and what the next request was built from. Only ever added, never changed.
    chain_observation = "chain.observation"
    chain_memory = "chain.memory"
    chain_projection = "chain.projection"


# Display level per event (design doc §9.3). Filtering changes the view, never the log.
EVENT_LEVELS: dict[str, str] = {}
_LEVEL_GROUPS = {
    "L0": (
        "run_created run_finished run_succeeded run_exhausted run_failed run_cancelled "
        "run_stopped run_interrupted validation_recorded"),
    "L1": (
        "run_started model_requested model_responded model_error action_invalid tool_started "
        "tool_completed tool_failed user_message assistant_message"),
    "L2": (
        "run_prepared run_recon_completed hypothesis_updated "
        "flag_candidate_found todo_updated note_updated "
        "context_compacted skill_loaded knowledge_retrieved experience_injected runtime_status"),
    "L3": "artifact_created",
}
for _level, _names in _LEVEL_GROUPS.items():
    for _name in _names.split():
        EVENT_LEVELS[EventType[_name].value] = _level
del _LEVEL_GROUPS, _level, _name, _names


def event_level(event_type: EventType | str) -> str:
    return EVENT_LEVELS.get(getattr(event_type, "value", event_type), "L2")


class Event(BaseModel):
    model_config = ConfigDict(extra="allow")

    event_id: str
    run_id: str
    seq: int
    timestamp: datetime = Field(default_factory=lambda: datetime.now().astimezone())
    event_type: EventType
    data: dict[str, Any] = Field(default_factory=dict)
    # Tool lifecycle state for resume semantics: RUNNING -> COMPLETED / UNKNOWN
    call_state: str | None = None
    prev_hash: str = "0" * 64
    hash: str = ""
    schema_version: int = 3
    level: str = "L1"
    correlation_id: str | None = None
    # The digest covers event_id, run_id, seq, event_type, data, call_state and
    # prev_hash only; timestamp/level/correlation_id are outside the chain.
    hash_version: str = "ctf-sha256-v1"


def event_digest(payload: dict[str, Any]) -> str:
    """The chain digest of one event payload.

    Both writers - the run's own log and the repository's `append_event` - must
    hash the same bytes, or a chain that is intact in the database looks broken
    to `verify_chain` (and the other way round). `default=str` keeps a value
    JSON cannot encode from crashing the run mid-event; `data or {}` keeps a
    missing payload from changing the shape of the digest input.
    """
    body = {**payload, "data": payload.get("data") or {}}
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()
