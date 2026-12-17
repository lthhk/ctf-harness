"""Experience Filter: select trustworthy, reusable experience (design doc §4.7.6B)."""
from __future__ import annotations

from typing import Any

from ..models.agent import Attempt, AttemptOutcome, FlagValidation


class ExperienceFilter:
    """Positive candidates require accepted flag + tool-level evidence + no shortcut.
    Negative candidates require evidence-backed failures, distinguished from random errors."""

    def filter_positive(
        self,
        flag_validation: FlagValidation | None,
        attempts: list[Attempt],
        trace_status: str | None,
    ) -> bool:
        if flag_validation is None or flag_validation.status != "accepted":
            return False
        if trace_status in ("shortcut_suspected", "trace_unverified"):
            return False
        has_tool_evidence = any(
            a.artifact_refs and a.outcome == AttemptOutcome.accepted for a in attempts
        )
        return has_tool_evidence

    def filter_negative(self, attempts: list[Attempt]) -> list[Attempt]:
        """Only evidence-backed failures; never turn one random failure into a rule."""
        return [a for a in attempts if a.outcome in (
            AttemptOutcome.hypothesis_rejected,
            AttemptOutcome.tool_misuse,
            AttemptOutcome.environment_issue,
        ) and a.observation_summary]

    @staticmethod
    def scrub(text: str) -> str:
        """Remove flag/platform secrets before writing to reusable memory."""
        import re
        text = re.sub(r"flag\{[^}]+\}", "<FLAG_REDACTED>", text)
        text = re.sub(r"ctfd_[A-Za-z0-9]+", "<TOKEN_REDACTED>", text)
        return text
