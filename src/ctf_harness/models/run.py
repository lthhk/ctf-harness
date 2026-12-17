"""RunManifest / RunState / RunStatus / BudgetState (design doc §6.1, §4.10.2)."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from .agent import Candidate
from pydantic import BaseModel, ConfigDict, Field

from .context import ContextState
from .challenge import Limits


class SamplingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    temperature: float = 0.6
    top_p: float = 0.95
    top_k: int = 20
    min_p: float = 0.0
    max_output_tokens: int = 2048
    thinking: bool = True


class RunStatus(str, Enum):
    CREATED = "CREATED"
    PREPARING = "PREPARING"
    RECON = "RECON"
    SOLVING = "SOLVING"
    VERIFYING = "VERIFYING"
    SUCCEEDED = "SUCCEEDED"
    EXHAUSTED = "EXHAUSTED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    # Terminal outcomes of a run that stopped without a harness fault.  A run
    # that ends is either solved (the validator accepted the delivered value)
    # or it is not; there is no third state that means "it ended, nobody knows".
    INTERRUPTED = "INTERRUPTED"
    STOPPED = "STOPPED"


#: The state a run used to end in when it delivered a candidate that nobody
#: judged.  It is retired: a run that ended is either solved or it is not.
RETIRED_STATUSES = frozenset({"COMPLETED_UNVERIFIED"})

#: The reason a record carries when it was written before the acceptance rule
#: was unified.  A migration and the re-judgement script share the wording so
#: that both of them can find the same records.
LEGACY_UNVERIFIED_REASON = "legacy run without an accepted validation"


def normalize_status(status: str | None) -> str:
    """The status of a record in the current vocabulary.

    A record written before the retired state was removed is mapped onto the
    state it really means: the run ended without an accepted answer.  It is
    never mapped onto a success - only the acceptance rule can say that.
    """
    text = str(status or "").strip()
    if text in RETIRED_STATUSES:
        return RunStatus.STOPPED.value
    return text


class StopCode(str, Enum):
    MAX_STEPS_REACHED = "max_steps_reached"
    TOKEN_BUDGET_EXHAUSTED = "token_budget_exhausted"
    TOOL_CALL_LIMIT_EXHAUSTED = "tool_call_limit_exhausted"
    WALL_TIME_EXHAUSTED = "wall_time_exhausted"
    FLAG_REJECTION_LIMIT = "flag_rejection_limit"
    FORMAT_REJECTION_LIMIT = "format_rejection_limit"
    # The model delivered a value and the validator refused it.  The run ends
    # without a solution, which is not a harness fault and not a budget event.
    CANDIDATE_REJECTED = "candidate_rejected"
    USER_CANCELLED = "user_cancelled"
    MODEL_STOPPED = "model_stopped"
    NO_PROGRESS = "no_progress"
    INVALID_ACTION_LIMIT = "invalid_action_limit"
    EMPTY_RESPONSE = "empty_response"
    # The reply was cut off at the output cap before it could carry an
    # action. This is the run's output budget, not a backend fault.
    OUTPUT_TRUNCATED = "output_truncated"
    # The provider account cannot serve the request any more (no balance, no
    # quota): neither the harness nor the task is at fault.
    PROVIDER_QUOTA_EXHAUSTED = "provider_quota_exhausted"
    # The run died inside the harness's own code (a NameError, a bad index, a
    # wrong type). It is not the provider's fault and not the task's, and it must
    # not be filed as an infrastructure failure.
    HARNESS_ERROR = "harness_error"
    # The admission controller refused the request because the projection does
    # not fit the model's context window. A harness limitation, counted apart:
    # it used to fall through to RUNTIME_ERROR and be filed as an infra fault.
    CONTEXT_WINDOW_EXCEEDED = "context_window_exceeded"
    RUNTIME_ERROR = "runtime_error"
    PROCESS_INTERRUPTED = "process_interrupted"


class RunManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now().astimezone())
    challenge_id: str
    challenge_snapshot_sha256: str = ""
    harness_commit: str = "unknown"
    python_version: str = ""
    dependency_lock_sha256: str = ""
    # Digest of the source tree; used when no revision is available.
    source_digest: str = ""
    model_id: str = ""
    model_revision: str = ""
    tokenizer_revision: str = ""
    quantization: str | None = None
    backend_name: str = "openai-compatible"
    backend_version: str = ""
    sampling: SamplingConfig = Field(default_factory=SamplingConfig)
    executor_image_digest: str = "local-subprocess"
    tool_versions: dict[str, str] = Field(default_factory=dict)
    limits: Limits = Field(default_factory=Limits)
    network_profile: str = "offline"
    runtime_profile: str = "base"
    effective_config: dict[str, Any] = Field(default_factory=dict)
    # real_model | test | unknown; derived from the Gateway type, never from a name string.
    execution_origin: str = "unknown"
    skill_versions: dict[str, str] = Field(default_factory=dict)


class BudgetState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tokens_used: int = 0
    tokens_limit: int = 200000
    tool_calls_used: int = 0
    tool_calls_limit: int = 60
    wall_time_start: datetime = Field(default_factory=lambda: datetime.now().astimezone())
    wall_time_limit_seconds: int = 1800
    consecutive_no_progress: int = 0
    flag_rejections: int = 0
    # Format rejections are counted apart: a format fix must not burn the
    # independent-verification rejection budget.
    format_rejections: int = 0
    model_requests: int = 0
    model_turns: int = 0
    repair_requests: int = 0
    reported_tokens: int = 0
    estimated_tokens: int = 0
    unknown_usage_calls: int = 0
    # Control accounting: the estimate for unknown usage and the amount that is
    # admitted but not settled yet.
    estimated_unknown_debit: int = 0
    reserved_inflight: int = 0


class FlagStatus(str, Enum):
    candidate = "candidate"
    format_valid = "format_valid"
    accepted = "accepted"
    rejected = "rejected"


class TraceStatus(str, Enum):
    trace_supported = "trace_supported"
    trace_unverified = "trace_unverified"
    shortcut_suspected = "shortcut_suspected"


class VerificationStatus(str, Enum):
    NOT_CHECKED = "NOT_CHECKED"
    FORMAT_VALID = "FORMAT_VALID"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"
    UNAVAILABLE = "UNAVAILABLE"
    ERROR = "ERROR"


class RunState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str
    status: RunStatus = RunStatus.CREATED
    context: ContextState = Field(default_factory=ContextState)
    budget: BudgetState = Field(default_factory=BudgetState)
    flag_status: FlagStatus = FlagStatus.candidate
    trace_status: TraceStatus | None = None
    candidate_flag: str | None = None
    # Every submitted candidate keeps its own provenance; they never share a source.
    candidates: list[Candidate] = Field(default_factory=list)
    final_answer: str | None = None
    # Independent of the run status: a run may stop early yet hold a verified answer.
    verification_status: VerificationStatus = VerificationStatus.NOT_CHECKED
    stop_code: StopCode | None = None
    failure_reason: str | None = None
    # assisted as soon as a person adds input during the run; never mixed into autonomous figures.
    interaction: Literal["autonomous", "assisted"] = "autonomous"
    updated_at: datetime = Field(default_factory=lambda: datetime.now().astimezone())
