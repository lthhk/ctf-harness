"""Local directory Challenge Adapter (design doc §3.2 step 1, §4.1).

Validates challenge.yaml schema, ensures attachments stay inside the challenge
dir, checks file sizes/counts, and confirms validator_ref exists WITHOUT reading
the secret content.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import ValidationError

from ..config import Settings
from ..models.challenge import ChallengeSpec


class ChallengeValidationError(ValueError):
    pass


@dataclass
class LoadedChallenge:
    spec: ChallengeSpec
    root: Path
    description_text: str
    attachments: dict[str, bytes] = field(default_factory=dict)  # rel -> content
    snapshot_sha256: str = ""
    # The credential the task hands to the agent (username / password).  A judge
    # may need it to ask the target a question the agent already asked.
    access: dict[str, str] = field(default_factory=dict)


class LocalChallengeAdapter:
    MAX_FILE_BYTES = 50 * 1024 * 1024
    MAX_TOTAL_BYTES = 200 * 1024 * 1024
    MAX_FILES = 200
    MAX_DEPTH = 8

    def __init__(self, validators_root: Path | None = None):
        self.validators_root = validators_root or Settings.load().validators_root

    def load(self, challenge_dir: Path | str) -> LoadedChallenge:
        root = Path(challenge_dir).resolve()
        if not root.is_dir():
            raise ChallengeValidationError(f"not a directory: {root}")
        cfg_path = root / "challenge.yaml"
        if not cfg_path.exists():
            raise ChallengeValidationError("missing challenge.yaml")
        try:
            raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
            spec = ChallengeSpec(**raw)
        except (ValidationError, yaml.YAMLError) as exc:
            raise ChallengeValidationError(f"invalid challenge.yaml: {exc}") from exc

        # Description
        desc_path = self._safe_path(root, spec.description)
        description = desc_path.read_text(encoding="utf-8", errors="replace") if desc_path.exists() else ""

        # Attachments: relative paths, no traversal, no symlink escape, size limits
        attachments: dict[str, bytes] = {}
        total = 0
        for rel in spec.attachments:
            # `_safe_path` resolves the path, and a resolved path is never a
            # symlink, so the check has to look at the entry the spec named.
            if (root / rel).is_symlink():
                raise ChallengeValidationError(f"symlink attachments are not allowed: {rel}")
            path = self._safe_path(root, rel)
            if not path.is_file():
                raise ChallengeValidationError(f"attachment not found: {rel}")
            size = path.stat().st_size
            if size > self.MAX_FILE_BYTES:
                raise ChallengeValidationError(f"attachment too large: {rel} ({size} bytes)")
            total += size
            if total > self.MAX_TOTAL_BYTES:
                raise ChallengeValidationError("total attachment size exceeds limit")
            if len(path.parts) - len(root.parts) > self.MAX_DEPTH:
                raise ChallengeValidationError(f"attachment path too deep: {rel}")
            attachments[rel] = path.read_bytes()
        if len(attachments) > self.MAX_FILES:
            raise ChallengeValidationError("too many attachments")

        # Confirm validator reference exists, but do NOT read secret content.
        self._check_validator_ref(spec.flag.validator_ref)

        snapshot = self._snapshot_hash(root, cfg_path, attachments)
        return LoadedChallenge(
            spec=spec, root=root, description_text=description,
            attachments=attachments, snapshot_sha256=snapshot,
        )

    def _safe_path(self, root: Path, rel: str) -> Path:
        p = Path(rel)
        if p.is_absolute():
            raise ChallengeValidationError(f"absolute attachment path not allowed: {rel}")
        if ".." in p.parts:
            raise ChallengeValidationError(f"path traversal not allowed: {rel}")
        resolved = (root / p).resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            raise ChallengeValidationError(f"path escapes challenge directory: {rel}")
        return resolved

    def _check_validator_ref(self, ref: str) -> None:
        reg = self.validators_root / "registry.yaml"
        if not reg.exists():
            raise ChallengeValidationError("validator registry.yaml missing")
        data = yaml.safe_load(reg.read_text(encoding="utf-8")) or {}
        validators = data.get("validators", {})
        key = ref.split(":", 1)[-1]
        if ref not in validators and key not in validators:
            raise ChallengeValidationError(f"validator_ref not found: {ref}")
        # `local:` refs point at a secret digest file; other kinds (format-only,
        # remote checkers) are registered but keep no secret here.
        secret_rel = validators.get(ref) or validators.get(key) or f"{key}.flag.json"
        if ref.startswith("local:") and not (self.validators_root / secret_rel).exists():
            raise ChallengeValidationError(f"validator secret file missing for: {ref}")

    @staticmethod
    def _snapshot_hash(root: Path, cfg_path: Path, attachments: dict[str, bytes]) -> str:
        h = hashlib.sha256()
        h.update(cfg_path.read_bytes())
        for rel in sorted(attachments):
            h.update(rel.encode("utf-8"))
            h.update(attachments[rel])
        return h.hexdigest()

    def copy_attachments_to_workspace(self, loaded: LoadedChallenge, workspace_root: Path) -> None:
        """Stage read-only challenge attachments into the run workspace."""
        dest_root = workspace_root / "attachments"
        dest_root.mkdir(parents=True, exist_ok=True)
        for rel, content in loaded.attachments.items():
            # rel is like "attachments/public.pem"; dest_root is already <workspace>/attachments.
            # Strip a leading "attachments/" to avoid duplicating the segment.
            rel_path = Path(rel)
            if rel_path.parts and rel_path.parts[0] == "attachments":
                rel_path = Path(*rel_path.parts[1:])
            dest = (dest_root / rel_path).resolve()
            try:
                dest.relative_to(dest_root)
            except ValueError:
                raise ChallengeValidationError(f"attachment escapes workspace: {rel}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
