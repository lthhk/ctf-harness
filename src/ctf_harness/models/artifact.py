"""Artifact model: raw files and outputs addressed by SHA-256 content hash."""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Artifact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifact_id: str
    uri: str  # artifact://sha256/<hex>
    sha256: str
    kind: str  # tool_output | file_artifact | network_exchange | debugger_observation
    path: str  # relative to runs/<run_id>/artifacts/sha256/<hex>
    size_bytes: int
    run_id: str
    created_at: datetime = Field(default_factory=lambda: datetime.now().astimezone())
