"""Format-only validator for authorized black-box training tasks.

These tasks do not expose a local expected-flag digest. The validator therefore
only checks that the candidate matches the task's declared output format. A match
is FORMAT_VALID: it is never reported as an accepted or verified answer.
"""
from __future__ import annotations

import hashlib

from ..models.agent import FlagValidation

_META = ".^$*+?()[]{}|"


def _literal_prefix(regex: str) -> str:
    """Fixed literal text at the start of a regex (conservative; empty if unsure)."""
    out: list[str] = []
    i = 0
    while i < len(regex):
        ch = regex[i]
        if not out and ch == "^":
            i += 1
            continue
        if ch == "\\":
            if i + 1 >= len(regex):
                break
            nxt = regex[i + 1]
            if nxt.isalnum():
                break
            out.append(nxt)
            i += 2
            continue
        if ch in _META:
            break
        out.append(ch)
        i += 1
    return "".join(out)


def _literal_suffix(regex: str) -> str:
    """Fixed literal text at the end of a regex (conservative; empty if unsure)."""
    out: list[str] = []
    i = len(regex) - 1
    while i >= 0:
        ch = regex[i]
        if not out and ch == "$":
            i -= 1
            continue
        if i > 0 and regex[i - 1] == "\\":
            if ch.isalnum():  # \d, \w, \Z ...: not a fixed literal
                break
            out.append(ch)
            i -= 2
            continue
        if ch in _META:
            break
        out.append(ch)
        i -= 1
    return "".join(reversed(out))


def describe_format_mismatch(candidate: str, regex: str) -> str | None:
    """Describe a shape mismatch using only the candidate and the declared regex.

    The regex is already public to the agent in the rejection message, so
    reporting its fixed literal head/tail leaks nothing about the expected flag.
    """
    import re

    try:
        if re.fullmatch(regex, candidate) is not None:
            return None
    except re.error:
        return None
    prefix, suffix = _literal_prefix(regex), _literal_suffix(regex)
    problems: list[str] = []
    if prefix and not candidate.startswith(prefix):
        problems.append(f"开头应为 {prefix!r}，实际为 {candidate[:len(prefix)]!r}")
    if suffix and not candidate.endswith(suffix):
        problems.append(f"结尾应为 {suffix!r}，实际为 {candidate[-len(suffix):]!r}")
    if not problems:
        return f"长度 {len(candidate)}，未匹配格式正则；请检查多余字符、空白或缺失片段"
    return f"长度 {len(candidate)}；" + "；".join(problems)


class FormatFlagValidator:
    """Validate a candidate against a declared output format without a secret."""

    validation_kind = "format"
    version = "format-1.1"

    def format_valid(self, candidate: str, regex: str) -> bool:
        import re

        try:
            return re.fullmatch(regex, candidate) is not None
        except re.error:
            return False

    def validate(
        self,
        candidate: str,
        validator_ref: str,
        run_id: str,
        validation_id: str = "FV-001",
        first_seen_attempt_id: str | None = None,
        first_seen_artifact_ref: str | None = None,
        format_regex: str = r"FLAG\{[^}]+\}",
    ) -> FlagValidation:
        candidate_hash = "sha256:" + hashlib.sha256(candidate.encode("utf-8")).hexdigest()
        status = "format_valid" if self.format_valid(candidate, format_regex) else "rejected"
        return FlagValidation(
            validation_id=validation_id,
            run_id=run_id,
            candidate_hash=candidate_hash,
            status=status,
            validator_type="local",
            validation_kind=self.validation_kind,
            validator_version=self.version,
            first_seen_attempt_id=first_seen_attempt_id,
            first_seen_artifact_ref=first_seen_artifact_ref,
        )
