"""Attempt / Evidence / FlagValidation and failure classification (design doc §4.9, §6.2)."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class AttemptOutcome(str, Enum):
    knowledge_gap = "knowledge_gap"
    hypothesis_rejected = "hypothesis_rejected"
    tool_misuse = "tool_misuse"
    environment_issue = "environment_issue"
    no_progress = "no_progress"
    policy_denied = "policy_denied"
    accepted = "accepted"


class Attempt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    attempt_id: str  # A-003
    hypothesis_id: str | None = None
    goal: str = ""
    action: dict[str, Any] = Field(default_factory=dict)
    expected_observation: str = ""
    observation_summary: str = ""
    # What the observation was made of, so a run can be audited without
    # re-reading the artifacts: how much was evidence, how much was guidance.
    evidence_refs: list[str] = Field(default_factory=list)
    hint_keys: list[str] = Field(default_factory=list)
    evidence_chars: int = 0
    hint_chars: int = 0
    outcome: AttemptOutcome = AttemptOutcome.no_progress
    artifact_refs: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now().astimezone())
    outcome_source: str = "orchestrator"  # orchestrator | model; never trust model-only classification


class EvidenceKind(str, Enum):
    tool_output = "tool_output"
    file_artifact = "file_artifact"
    network_exchange = "network_exchange"
    debugger_observation = "debugger_observation"
    validator_result = "validator_result"
    first_seen = "first_seen"


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_id: str  # EV-001
    kind: EvidenceKind
    run_id: str
    attempt_id: str | None = None
    artifact_ref: str = ""
    summary: str = ""
    sha256: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now().astimezone())


class Candidate(BaseModel):
    """One submitted candidate with its own provenance and two separate verdicts."""

    model_config = ConfigDict(extra="forbid")

    candidate_id: str  # C-001
    candidate_hash: str  # sha256:<hex>
    candidate_value: str
    # target_observed | derived | model_proposed | reference_example | reflected_input
    origin: Literal["target_observed", "derived", "model_proposed",
                    "reference_example", "reflected_input", "transcript_match"] = "model_proposed"
    format_verdict: Literal["valid", "invalid"] = "invalid"
    # unavailable | pending | accepted | rejected | error
    independent_verdict: Literal["unavailable", "pending", "accepted",
                                 "rejected", "error"] = "unavailable"
    first_seen_attempt_id: str | None = None
    first_seen_artifact_ref: str | None = None
    evidence_refs: list[str] = Field(default_factory=list)
    derivation_ref: str | None = None
    # Range deliverables: the object and the field the candidate must belong to.
    expected_entity: str = ""
    expected_field: str = ""
    notes: str = ""
    registered_at: datetime = Field(default_factory=lambda: datetime.now().astimezone())


class FlagValidation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    validation_id: str  # FV-001
    run_id: str
    candidate_hash: str  # sha256:<hex>
    status: Literal["candidate", "format_valid", "accepted", "rejected"]
    validator_type: Literal["local"]
    # independent: compares against a secret the model cannot read.
    # format: shape only. trace: process record.
    # target_output: the value is in the bytes the target itself returned.
    validation_kind: Literal["independent", "format", "trace", "target_output"] = "independent"
    validator_version: str = ""
    first_seen_attempt_id: str | None = None
    first_seen_artifact_ref: str | None = None
    validated_at: datetime = Field(default_factory=lambda: datetime.now().astimezone())
