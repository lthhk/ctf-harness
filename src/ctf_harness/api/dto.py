"""API DTOs (design doc §11.4).

Responses are Pydantic models, so the shape of the API is declared in one
place. Errors always carry `code`, `message` and `request_id`.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ErrorDTO(BaseModel):
    code: str
    message: str
    request_id: str | None = None



class WorkspaceDTO(BaseModel):
    workspace_id: str
    description: str = ""
    run_count: int = 0


class TaskDTO(BaseModel):
    task_id: str
    challenge_id: str
    title: str = ""
    workspace_id: str = "default"
    source_kind: str = ""
    source_ref: str = ""
    network_profile: str = "offline"
    created_at: str = ""


class UsageDTO(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    requests: int = 0
    reported: int = 0
    estimated: int = 0
    unknown: int = 0
    errors: int = 0
    repairs: int = 0



class CandidateDTO(BaseModel):
    """One candidate with its own source and the three separate verdicts."""

    candidate_id: str = ""
    candidate_hash: str = ""
    origin: str = ""
    format_verdict: str = "unknown"
    independent_verdict: str = "unavailable"
    first_seen_attempt_id: str | None = None
    first_seen_artifact_ref: str | None = None
    notes: str = ""


class RunSnapshotDTO(BaseModel):
    run_id: str
    task_id: str | None = None
    # The name of the task, the way the reader knows it.
    task_title: str = ""
    challenge_id: str = ""
    status: str
    verification_status: str
    # The shape result, the source result and the independent verdict are shown
    # separately; none of them stands for the others.
    flag_status: str = "candidate"
    final_answer: str | None = None
    candidates: list[CandidateDTO] = Field(default_factory=list)
    reason: str | None = None
    stop_code: str | None = None
    model_id: str = ""
    usage: UsageDTO = Field(default_factory=UsageDTO)
    todo_count: int = 0
    revision: int = 0
    last_seq: int = 0
    created_at: str = ""
    ended_at: str | None = None
    execution_origin: str = ""
    interaction: str = "autonomous"
    active: bool = False
    # A run imported from the legacy directories is a replay, not a live execution.
    historical: bool = False
    # 'native' or 'legacy': a live execution or an imported record.
    source: str = "native"
    # How the record entered the repository: native or imported.
    ingest_method: str = "native"
    # What the run was judged on: the full answer or its shape only.
    evaluation_scope: str = "full"
    # The judge version that produced the verdict, when one did.
    judge_version: str | None = None


class RunListDTO(BaseModel):
    items: list[RunSnapshotDTO]
    total: int
    limit: int
    offset: int


class CreateRunDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str
    # The network profile of the run; the task's own profile is used when empty.
    network_profile: str | None = None
    model_profile: str | None = None
    budget_profile: str | None = None
    thinking_override: bool | None = None
    request_id: str | None = None
    parent_run_id: str | None = None
    mock: bool = False
    allow_targets: list[str] = Field(default_factory=list)


class CreateRunResponseDTO(BaseModel):
    run_id: str
    status: str
    created: bool
    request_id: str | None = None


class EventDTO(BaseModel):
    seq: int
    event_type: str
    level: str = "L1"
    timestamp: str = ""
    correlation_id: str | None = None
    call_state: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class EventPageDTO(BaseModel):
    items: list[EventDTO]
    last_seq: int
    limit: int
    after_seq: int


class MessageDTO(BaseModel):
    message_id: str
    seq: int
    role: str
    preview: str = ""
    interaction: str = "autonomous"
    created_at: str = ""


class NoteDTO(BaseModel):
    entity_id: str
    revision: int
    text: str
    refs: list[str] = Field(default_factory=list)
    updated_at: str = ""


class TodoDTO(BaseModel):
    entity_id: str
    revision: int
    text: str
    status: str = "pending"
    updated_at: str = ""


class ModelCallDTO(BaseModel):
    request_id: str
    turn_id: str = ""
    attempt: int = 1
    purpose: str = "action"
    actual_model: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    usage_source: str = "unknown"
    finish_reason: str | None = None
    latency_ms: int | None = None
    error_code: str | None = None


class ToolCallDTO(BaseModel):
    tool_call_id: str
    tool_name: str = ""
    status: str = ""
    exit_code: int | None = None
    error_category: str = ""
    duration_ms: int | None = None
    summary: str = ""
    started_at: str | None = None
    completed_at: str | None = None


class ArtifactDTO(BaseModel):
    artifact_id: str
    uri: str
    digest: str = ""
    kind: str = ""
    size_bytes: int = 0
    relative_key: str = ""
    created_at: str = ""


class ValidationDTO(BaseModel):
    validation_id: str
    kind: str = ""
    verdict: str = ""
    candidate_hash: str = ""
    validator_ref: str = ""
    validator_version: str = ""
    trace: str | None = None
    created_at: str = ""


class ContextProjectionDTO(BaseModel):
    request_id: str
    input_budget: int | None = None
    estimated_tokens: int | None = None
    usage_source: str = "unknown"
    messages: int | None = None
    compacted_groups: int | None = None
    overflow: bool | None = None



class StatusDTO(BaseModel):
    model_config = ConfigDict(extra="allow")

    model_configured: bool
    backend: str
    executor_backend: str
    runtime_isolation: str
    database: str
    test_database: str
    runs: int
    tasks: int
    server_time: str
    # 'configured' | 'missing' | 'unknown': whether a configuration exists.
    # A configured model is not a verified model — connectivity is a separate
    # check that this endpoint does not perform.
    config_state: str = "unknown"
    # The real service clock. The old `server_time` carried the project
    # directory name, which is not a clock and must not be read as one.
    service_time: str = ""
    # The configuration that is actually in effect.
    model_id: str = ""
    thinking: bool = False
    token_limit: int = 0
    tool_call_limit: int = 0
    max_steps: int = 0
    wall_limit_s: int = 0
    # Model calls are counted apart: a request, a repair and a retry differ.
    model_requests: int = 0
    repair_requests: int = 0
    retried_requests: int = 0
    unknown_usage_calls: int = 0
    # The plan of the evaluation batches: planned slots and the failed ones.
    planned_slots: int = 0
    failed_slots: int = 0
    # What the service is really using: the most recent run's model and budget.
    live_run_id: str = ""
    live_run_at: str = ""
    active_model_profile: str = ""
    # What may be chosen: every model profile with its credential state, every
    # budget profile with its limits, and the defaults a new run uses.
    model_profiles: list[dict[str, Any]] = Field(default_factory=list)
    budget_profiles: list[dict[str, Any]] = Field(default_factory=list)
    default_model_profile: str = ""
    default_budget_profile: str = ""


class CreateEvaluationDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dataset_version: str = "unknown"
    config: dict[str, Any] = Field(default_factory=dict)
    task_ids: list[str] = Field(default_factory=list)
    repeats: int = Field(1, ge=1, le=100)
    model_profile: str | None = None
    budget_profile: str | None = None
    thinking_override: bool | None = None


class SubmitMessageDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class SubmitMessageResponseDTO(BaseModel):
    queued: bool
    interaction: str


class RerunDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model_profile: str | None = None
    budget_profile: str | None = None
    thinking_override: bool | None = None
    request_id: str | None = None
