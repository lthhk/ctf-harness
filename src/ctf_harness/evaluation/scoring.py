"""The frozen scoring protocol.

A result is only interpretable when it says what was judged and how. The protocol
fixes three things: which artefact the judge reads (the submitted candidate, the
final deliverable or the whole transcript), what counts as a verdict, and the
version of the rules themselves.

The protocol never changes a run's own verdict; it only says how the recorded
facts are read.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .metrics import REJECTED, VERIFIED, RunRecord

# accepted | rejected | unknown
Verdict = str


@dataclass(frozen=True)
class ScoringProtocol:
    """Which artefact the judge reads, and under which version."""

    version: str = "scoring-v1"
    # candidate: the submitted candidate; deliverable: the final delivery;
    # transcript: the whole transcript of the run.
    scope: str = "candidate"

    def judge(self, record: RunRecord) -> Verdict:
        """The run level verdict under this protocol.

        Only an explicitly recorded independent verdict judges the run. The
        transcript scope cannot prove correctness without the secret, and a shape
        check never judges the answer, so both stay unknown.
        """
        if record.independent_verdict == VERIFIED:
            return "accepted"
        if record.independent_verdict == REJECTED:
            return "rejected"
        # No independent verdict: correctness is unknown, not a failure.
        return "unknown"

    def as_dict(self) -> dict[str, Any]:
        return {"version": self.version, "scope": self.scope}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ScoringProtocol":
        data = data or {}
        return cls(version=str(data.get("version", "scoring-v1")),
                   scope=str(data.get("scope", "candidate")))
