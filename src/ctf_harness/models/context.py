"""Structured Run State for Context Manager (design doc §4.6.2, §6)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

MessageRole = Literal["system", "task", "user", "assistant", "tool", "summary", "state"]


class Message(BaseModel):
    """One entry of the model-visible history. Tool schemas travel in the request, not here."""
    model_config = ConfigDict(extra="forbid")

    role: MessageRole
    content: str
    # Set for assistant tool calls and their results; a group is assistant+tool with the same ids.
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    tool_call_id: str | None = None
    # Dropped from the projection after compaction while kept in history.
    compacted: bool = False
    # Superseded by a newer snapshot (state); also out of the projection, but not a compaction.
    stale: bool = False
    # Discardable reference material (knowledge/skill text), removed before any summary is made.
    droppable: bool = False
    # Group id shared by an assistant turn and its results; never split by compaction.
    group: str = ""
    # Structured observation metadata: the refs are carried as fields, never parsed
    # back out of the rendered text.
    artifact_refs: list[str] = Field(default_factory=list)
    observation_id: str = ""
    source_kind: str = ""
    # Snapshot metadata of a compaction summary (previous summary, covered range, ...).
    summary_meta: dict[str, Any] = Field(default_factory=dict)


class ContextProjectionMeta(BaseModel):
    """What the model request was built from. Facts about the request, never sent to the model."""
    model_config = ConfigDict(extra="forbid")

    input_budget: int
    estimated_tokens: int
    usage_source: Literal["tokenizer", "estimated"] = "estimated"
    margin_ratio: float = 0.15
    soft_trigger: float = 0.8
    messages: int
    compacted_groups: int = 0
    compactions: int = 0
    overflow: bool = False


class VerifiedFact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact_id: str  # F-001
    statement: str
    evidence_refs: list[str] = Field(default_factory=list)


class Pin(BaseModel):
    """Evidence the run keeps in front of the model whatever gets compacted.

    A pin is either a literal value that must be used verbatim, or a slice of
    an artifact that the harness re-reads on every projection. Both live in the
    run state, not in the message history, so a compaction cannot remove them.
    """

    model_config = ConfigDict(extra="forbid")

    pin_id: str  # P-001
    text: str = ""
    artifact_ref: str = ""
    line_range: tuple[int, int] | None = None
    evidence_refs: list[str] = Field(default_factory=list)


class Hypothesis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hypothesis_id: str  # H-001
    statement: str
    status: Literal["active", "supported", "rejected"] = "active"
    evidence_refs: list[str] = Field(default_factory=list)


class ContextState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verified_facts: list[VerifiedFact] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    current_goal: str = ""
    recent_observations: list[str] = Field(default_factory=list)  # one line per recent observation
    pins: list[Pin] = Field(default_factory=list)
    selected_skills: list[str] = Field(default_factory=list)
    injected_skills: list[str] = Field(default_factory=list)
    knowledge_refs: list[str] = Field(default_factory=list)
    knowledge_snippets: list[str] = Field(default_factory=list)
    plan: list[str] = Field(default_factory=list)
    plan_index: int = 0
    failure_memory: list[str] = Field(default_factory=list)
    user_messages: list[str] = Field(default_factory=list)
    # Model-visible history; the structured fields above stay for export only.
    messages: list[Message] = Field(default_factory=list)
    projection: ContextProjectionMeta | None = None
