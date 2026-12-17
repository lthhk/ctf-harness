"""ChallengeSpec: challenge input and authorization boundary (design doc §4.1.2)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RuntimeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["static", "service"] = "static"
    profile: str  # references runtime_profiles.yaml; never an arbitrary image
    network_profile: Literal["offline", "local_target", "authorized_remote"] = "offline"


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    wall_time_seconds: int = Field(default=1800, gt=0)
    cpu: int = Field(default=2, gt=0)
    memory_mb: int = Field(default=4096, gt=0)
    pids_limit: int = Field(default=256, gt=0)


class FlagSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format_regex: str = r"^flag\{[^}]+\}$"
    validator_ref: str  # e.g. local:rsa-basic; locates validator only, no flag content
    # Range deliverables name an object and a field; the candidate has to belong
    # to that object, not merely have the right shape.
    expected_entity: str = ""
    expected_field: str = ""


class SubmissionSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False


class Capabilities(BaseModel):
    """What the task itself declares about its solution shape.

    Checks that only make sense for one family of level (a blind extraction has
    a position loop and a secret length; a timing oracle needs an injected
    delay) are switched on here instead of being assumed for every task.
    """

    model_config = ConfigDict(extra="forbid")

    blind_extraction: bool = False
    timing_oracle: bool = False
    secret_len: int | None = None


class ChallengeSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = 1
    challenge_id: str
    title: str
    category_hints: list[str] = Field(default_factory=list)
    description: str = "description.md"
    attachments: list[str] = Field(default_factory=list)
    runtime: RuntimeSpec
    limits: Limits = Field(default_factory=Limits)
    flag: FlagSpec
    submission: SubmissionSpec = Field(default_factory=SubmissionSpec)
    capabilities: Capabilities = Field(default_factory=Capabilities)
    target_url: str | None = None
