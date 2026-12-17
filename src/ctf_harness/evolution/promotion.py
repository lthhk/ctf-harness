"""Promotion Gate: validation-gated skill evolution, human approval (L2, §4.7.6E/F).

Cannot auto-promote: system prompt, security policy, tool perms, network whitelist,
Docker config, Flag Validator, CTFd creds, executable scripts changing external state.
L3 auto-promotion is intentionally NOT implemented.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from ..config import Settings
from ..models.skill import SkillManifest, SkillStatus
from .validator import SkillValidator

import yaml


class PromotionGate:
    def __init__(self, candidates_root: Path | None = None, registry_root: Path | None = None):
        root = Settings.load().project_root
        self.candidates = candidates_root or (root / "skill_candidates")
        self.registry = registry_root or (root / "skill_registry")

    def evaluate(self, candidate_dir: Path) -> dict[str, Any]:
        checks: dict[str, Any] = {}
        validator = SkillValidator()
        checks["static"] = validator.static_check(candidate_dir)
        checks["sandbox"] = validator.sandbox_test(candidate_dir)
        # referenced knowledge/scripts/tests exist
        manifest_path = candidate_dir / "SKILL.yaml"
        try:
            skill = SkillManifest(**(yaml.safe_load(manifest_path.read_text()) or {}))
            checks["schema"] = {"ok": True, "name": skill.name, "version": skill.version,
                                "status": skill.status.value}
            checks["provenance"] = {"ok": bool(skill.provenance.get("created_from_runs")),
                                    "runs": skill.provenance.get("created_from_runs", [])}
        except Exception as exc:  # noqa: BLE001
            checks["schema"] = {"ok": False, "detail": str(exc)}
            checks["provenance"] = {"ok": False}
        passed = all(checks[k].get("ok", False) for k in ("static", "sandbox", "schema"))
        return {
            "candidate": str(candidate_dir),
            "checks": checks,
            "auto_promote_allowed": False,
            "recommendation": "validated -> staged -> active (requires HUMAN APPROVAL, L2)",
            "gate_passed": passed,
        }

    def promote_to_active(self, candidate_dir: Path, approved: bool) -> dict[str, Any]:
        """Only after gate passed AND explicit human approval. Never auto-called."""
        decision = self.evaluate(candidate_dir)
        if not approved:
            return {"promoted": False, "reason": "human approval not granted"}
        if not decision["gate_passed"]:
            return {"promoted": False, "reason": "gate not passed"}
        manifest = yaml.safe_load((candidate_dir / "SKILL.yaml").read_text()) or {}
        name = manifest.get("name", candidate_dir.name)
        dest = self.registry / name
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(candidate_dir, dest)
        data = dict(manifest)
        data["status"] = SkillStatus.active.value
        (dest / "SKILL.yaml").write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
        return {"promoted": True, "path": str(dest), "version": data.get("version")}
