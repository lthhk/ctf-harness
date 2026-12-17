"""ToolCall / FinishAction / ToolResult and status enum (design doc §4.2.2, §4.3.5, §5.3)."""
from __future__ import annotations

from enum import Enum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field





class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["tool_call"] = "tool_call"
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    # Legacy optional protocol fields: kept for compatibility, never required from the model.
    goal: str = ""
    hypothesis_id: str | None = None
    expected_observation: str = ""
    evidence_to_capture: list[str] = Field(
        default_factory=lambda: ["stdout", "stderr", "exit_code"]
    )


class FinishAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["finish"] = "finish"
    status: Literal["candidate_found", "no_progress", "abort"] = "candidate_found"
    candidate_flag: str | None = None
    summary: str = ""


AgentAction = Annotated[ToolCall | FinishAction, Field(discriminator="kind")]


class ToolStatus(str, Enum):
    ok = "ok"
    execution_error = "execution_error"
    timeout = "timeout"
    resource_exceeded = "resource_exceeded"
    policy_denied = "policy_denied"
    session_lost = "session_lost"
    invalid_arguments = "invalid_arguments"


class ToolResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_call_id: str  # TC-001
    status: ToolStatus
    exit_code: int | None = None
    summary: str = ""
    stdout_artifact: str | None = None  # artifact://sha256/...
    stderr_artifact: str | None = None
    truncated: bool = False
    duration_ms: int = 0
    metrics: dict[str, int] = Field(default_factory=dict)
    # Readable short result; the full output stays in the referenced artifacts.
    preview: str = ""
    output_size: int = 0
    artifact_refs: list[str] = Field(default_factory=list)
    # none | nonzero_exit | timeout | resource_exceeded | policy_denied | session_lost |
    # invalid_arguments | execution_error
    error_category: str = "none"
    # Internal-only raw bytes (never serialized to model/reports); consumed by ArtifactStore.
    _stdout: bytes | None = None
    _stderr: bytes | None = None
    # --- structured observation contract (design: source_kind separates data origins) ---
    observation_id: str = ""  # OBS-001
    # target_response | attachment | execution_output | workspace_content |
    # knowledge_reference | skill_reference | harness_feedback
    source_kind: str = "execution_output"
    request_ref: str = ""
    response_ref: str = ""
    content_type: str = "text/plain"
    # HTTP status and process exit code stay separate.
    http_status: int | None = None
    execution_status: str = ""
    truncated_reason: str = ""
