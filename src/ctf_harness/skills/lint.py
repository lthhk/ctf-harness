"""Skill linter: Schema, version, referenced files, sensitive-info checks (§4.7.6E)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from ..models.skill import SkillManifest

#: Matched against the lower-cased manifest, so every entry is lower-case.
SENSITIVE_PATTERNS = ("flag{", "ctfd_", "api_key", "password", "begin private key")


def lint_skill(skill_dir: Path) -> dict[str, Any]:
    manifest_path = skill_dir / "SKILL.yaml"
    if not manifest_path.exists():
        return {"name": skill_dir.name, "ok": False, "detail": "missing SKILL.yaml"}
    try:
        data = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
        skill = SkillManifest(**data)
    except Exception as exc:  # noqa: BLE001
        return {"name": skill_dir.name, "ok": False, "detail": f"schema: {exc}"}
    problems: list[str] = []
    # Referenced files must exist
    for ref in skill.scripts + skill.tests + skill.knowledge_refs:
        if not (skill_dir / ref).exists() and not (skill_dir.parent.parent / ref).exists():
            problems.append(f"missing ref: {ref}")
    # Sensitive info must not be baked into skills
    raw = manifest_path.read_text(encoding="utf-8")
    for token in SENSITIVE_PATTERNS:
        if token in raw.lower():
            problems.append(f"sensitive token: {token}")
    # Version must be immutable-looking semver
    import re
    if not re.match(r"^\d+\.\d+\.\d+$", skill.version):
        problems.append(f"bad version: {skill.version}")
    return {"name": f"{skill.name}@{skill.version}", "ok": not problems,
            "detail": "; ".join(problems) if problems else "OK"}


def lint_all(registry_root: Path) -> list[dict[str, Any]]:
    results = []
    for skill_dir in sorted(registry_root.iterdir()):
        if skill_dir.is_dir() and (skill_dir / "SKILL.yaml").exists():
            results.append(lint_skill(skill_dir))
    return results or [{"name": "(no skills)", "ok": True, "detail": "empty registry"}]
