"""Pydantic v2 domain models for the CTF harness (design doc §6)."""

from .challenge import ChallengeSpec, RuntimeSpec, Limits, FlagSpec, SubmissionSpec
from .context import ContextState, Hypothesis, VerifiedFact
from .run import (
    RunStatus, RunManifest, RunState, BudgetState, SamplingConfig,
    FlagStatus, TraceStatus,
)
from .tool import ToolCall, FinishAction, AgentAction, ToolResult, ToolStatus
from .agent import Attempt, AttemptOutcome, Evidence, EvidenceKind, FlagValidation
from .artifact import Artifact
from .skill import SkillManifest, SkillStatus
from .events import Event, EventType

__all__ = [
    "ChallengeSpec", "RuntimeSpec", "Limits", "FlagSpec", "SubmissionSpec",
    "ContextState", "Hypothesis", "VerifiedFact",
    "RunStatus", "RunManifest", "RunState", "BudgetState", "SamplingConfig",
    "FlagStatus", "TraceStatus",
    "ToolCall", "FinishAction", "AgentAction", "ToolResult", "ToolStatus",
    "Attempt", "AttemptOutcome", "Evidence", "EvidenceKind", "FlagValidation",
    "Artifact", "SkillManifest", "SkillStatus", "Event", "EventType",
]
