"""Pick the validator a challenge declares, and say what kind of check it is.

The kind decides what a verdict means: only `independent` can produce a verified
answer. `format` proves shape, `trace` describes the process, and `none` means
there is no validator at all.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from ..models.challenge import ChallengeSpec
from .flag_validator import LocalFlagValidator
from .format_validator import FormatFlagValidator

ValidationKind = Literal["independent", "format", "none"]


@dataclass(frozen=True)
class ValidatorBinding:
    kind: ValidationKind
    validator: Any = None
    ref: str = ""


def resolve_validator(
    spec: ChallengeSpec,
    local_validator: LocalFlagValidator | None = None,
    format_validator: FormatFlagValidator | None = None,
    access: dict[str, str] | None = None,
) -> ValidatorBinding:
    ref = spec.flag.validator_ref
    local = local_validator or LocalFlagValidator()
    if ref.startswith("format:"):
        # A judge established independently for this exact target outranks the
        # declared shape contract. Without one the shape is all there is.
        judge_ref = f"judge-{str(spec.challenge_id).strip().lower()}"
        if local.has_secret(judge_ref):
            return ValidatorBinding("independent", local, judge_ref)
        return ValidatorBinding("format", format_validator or FormatFlagValidator(), ref)
    if ref.startswith("local:"):
        return ValidatorBinding("independent", local, ref)
    if ref.startswith("natas:"):
        # The answer is a credential: it is judged where it belongs, by the
        # level it unlocks.
        from .natas_validator import NatasCredentialValidator
        return ValidatorBinding("independent", NatasCredentialValidator(access=access), ref)
    return ValidatorBinding("none", None, ref)
