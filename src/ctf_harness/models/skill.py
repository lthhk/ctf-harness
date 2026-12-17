"""SkillManifest: versioned knowledge pack (design doc §4.7.2 + §4.7.6C)."""
from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SkillStatus(str, Enum):
    captured = "captured"
    candidate = "candidate"
    validated = "validated"
    staged = "staged"
    active = "active"
    deprecated = "deprecated"
    quarantined = "quarantined"


class SkillManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version: str
    status: SkillStatus = SkillStatus.candidate
    tags: list[str] = Field(default_factory=list)
    matchers: dict[str, Any] = Field(default_factory=dict)  # extensions / keywords
    probe_questions: list[str] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    recommended_tools: list[str] = Field(default_factory=list)  # recommend only; never grant
    knowledge_refs: list[str] = Field(default_factory=list)
    scripts: list[str] = Field(default_factory=list)
    tests: list[str] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)
    common_traps: list[str] = Field(default_factory=list)
    # §4.7.6C extraction format
    problem_pattern: str = ""
    trigger_conditions: list[str] = Field(default_factory=list)
    procedure: list[str] = Field(default_factory=list)
    expected_observations: list[str] = Field(default_factory=list)
    failure_modes: list[str] = Field(default_factory=list)
    tool_dependencies: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
