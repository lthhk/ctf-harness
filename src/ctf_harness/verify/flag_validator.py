"""
Independent Flag Validator (design doc §4.8).

Expected flags are NEVER stored in challenge.yaml, mounted into the executor, or
injected into model context. Only salted SHA-256 digests live in validators/.
Comparison uses hmac.compare_digest (constant time). The validator returns only
accepted/rejected plus an error category — never the expected answer.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from pathlib import Path
from typing import Any

import yaml

from ..config import Settings
from ..models.agent import FlagValidation


class FlagValidatorError(RuntimeError):
    pass


class ValidatorUnavailable(RuntimeError):
    """The judge could not be reached, so the candidate was not judged at all.

    This is deliberately not a `FlagValidatorError`: that one ends the run as an
    infrastructure failure, while an unreachable judge must leave the run alive
    and the candidate unjudged - never "rejected".
    """


class LocalFlagValidator:
    def __init__(self, validators_root: Path | None = None):
        self.root = validators_root or Settings.load().validators_root
        self._registry: dict[str, str] = {}
        self._load_registry()

    validation_kind = "independent"
    version = "local-sha256-1.0"

    def _load_registry(self) -> None:
        path = self.root / "registry.yaml"
        if not path.exists():
            return
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        self._registry = {k: str(v) for k, v in data.get("validators", {}).items()}

    def format_valid(self, candidate: str, regex: str) -> bool:
        try:
            return re.fullmatch(regex, candidate) is not None
        except re.error:
            return False

    def _secret(self, validator_ref: str) -> tuple[str, str]:
        """The salt and the expected digest of one validator; never the answer."""
        key = validator_ref.split(":", 1)[-1]
        rel = self._registry.get(validator_ref) or self._registry.get(key) or f"{key}.flag.json"
        secret_path = self.root / rel
        if not secret_path.exists():
            raise FlagValidatorError(f"validator secret not found for ref {validator_ref!r}")
        secret = json.loads(secret_path.read_text(encoding="utf-8"))
        return str(secret["salt"]), str(secret["digest"])

    def has_secret(self, validator_ref: str) -> bool:
        """True when a judge secret for this ref exists.

        A ref without a secret is not a validator: the answer for it was never
        established, so only the shape can be checked.
        """
        key = validator_ref.split(":", 1)[-1]
        rel = self._registry.get(validator_ref) or self._registry.get(key) or f"{key}.flag.json"
        return (self.root / rel).exists()

    def find_in_text(self, text: str, validator_ref: str,
                     format_regex: str = r"^flag\{[^}]+\}$") -> str | None:
        """The flag inside a transcript, recognised by digest only.

        The training guide judges a run by an exact match in the transcript. The
        plaintext is never stored: every flag shaped string in the text is checked
        against the salted digest.
        """
        def _matches(pattern: str) -> list[str]:
            # finditer + group(0), not findall: a regex with a capture group
            # makes findall return the group instead of the whole flag, and the
            # digest of the group never matches.
            return [m.group(0) for m in re.finditer(pattern, text, flags=re.MULTILINE)]

        try:
            candidates = _matches(format_regex)
            if not candidates:
                # The declared regex is anchored for a full match; inside a
                # transcript the flag appears in the middle of a sentence.
                loose = format_regex.strip().removeprefix("^").removesuffix("$")
                candidates = _matches(loose)
        except re.error:
            return None
        if not candidates:
            return None
        try:
            salt, expected = self._secret(validator_ref)
        except FlagValidatorError:
            return None
        for candidate in dict.fromkeys(candidates):
            digest = hashlib.sha256((salt + candidate).encode("utf-8")).hexdigest()
            if hmac.compare_digest(digest, expected):
                return candidate
        return None

    def validate(
        self,
        candidate: str,
        validator_ref: str,
        run_id: str,

        validation_id: str = "FV-001",
        first_seen_attempt_id: str | None = None,
        first_seen_artifact_ref: str | None = None,
        format_regex: str = r"^flag\{[^}]+\}$",
    ) -> FlagValidation:
        """Validate a candidate flag. Returns only accepted/rejected; never the answer."""
        candidate_hash = "sha256:" + hashlib.sha256(candidate.encode("utf-8")).hexdigest()
        base = dict(
            validation_id=validation_id, run_id=run_id, candidate_hash=candidate_hash,
            validator_type="local", first_seen_attempt_id=first_seen_attempt_id,
            first_seen_artifact_ref=first_seen_artifact_ref,
        )
        key = validator_ref.split(":", 1)[-1]
        rel = self._registry.get(validator_ref) or self._registry.get(key) or f"{key}.flag.json"
        secret_path = self.root / rel
        if not secret_path.exists():
            raise FlagValidatorError(f"validator secret not found for ref {validator_ref!r}")
        secret = json.loads(secret_path.read_text(encoding="utf-8"))
        salt = secret["salt"]
        expected = secret["digest"]
        digest = hashlib.sha256((salt + candidate).encode("utf-8")).hexdigest()
        accepted = hmac.compare_digest(digest, expected)
        status = "accepted" if accepted else "rejected"
        return FlagValidation(
            **base, status=status,
            validation_kind=self.validation_kind, validator_version=self.version,
        )
