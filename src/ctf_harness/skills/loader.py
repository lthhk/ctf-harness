"""Skill loader: versioned manifests plus progressive disclosure (design doc §8.2).

A skill is disclosed in two steps. `list_entries` returns only the catalog
(id, name, version, one-line description), so the model can see what exists
without paying for the bodies. `read` returns the body and the reference
resources of one skill.

The entry file is `SKILL.md`; the existing `playbook.md` is still accepted, so
no skill has to be migrated.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from ..reference_guard import redact_examples
from ..models.skill import SkillManifest

ENTRY_FILES = ("SKILL.md", "playbook.md")
MAX_BODY_CHARS = 8000


class SkillLoader:
    def __init__(self, registry_root: Path):
        self.root = Path(registry_root)
        # Per-run snapshots of the skill bodies: an edit on disk must not change
        # a run that has already started.
        self._frozen: dict[str, dict[str, dict[str, Any]]] = {}

    def load_all(self, statuses: set[str] | None = None) -> list[SkillManifest]:
        skills = []
        for path in sorted(self.root.rglob("SKILL.yaml")):
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                skill = SkillManifest(**data)
                if skill.status.value in (statuses or {"active", "staged"}):
                    skills.append(skill)
            except Exception:  # noqa: BLE001 - invalid skills are skipped, not fatal
                continue
        return skills

    # ---------- progressive disclosure ----------
    def list_entries(self, statuses: set[str] | None = None) -> list[dict[str, Any]]:
        """The compact catalog: what exists, not what it contains."""
        entries: list[dict[str, Any]] = []
        for skill in self.load_all(statuses):
            entries.append({
                "id": skill.name,
                "name": skill.name,
                "version": skill.version,
                "description": self._summary(skill),
                "tags": list(skill.tags),
            })
        return entries

    def freeze_for_run(self, run_id: str) -> None:
        """Snapshot every skill body so a later edit cannot change this run."""
        frozen: dict[str, dict[str, Any]] = {}
        for skill in self.load_all():
            entry = self._read_entry(skill)
            if entry is not None:
                frozen[skill.name] = entry
        self._frozen[run_id] = frozen

    def read(self, skill_id: str, run_id: str | None = None) -> dict[str, Any] | None:
        """The body and the reference resources of one skill."""
        if run_id:
            frozen = self._frozen.get(run_id)
            if frozen is not None:
                return frozen.get(skill_id)
        skill = self._manifest(skill_id)
        if skill is None:
            return None
        return self._read_entry(skill)

    def _read_entry(self, skill: SkillManifest) -> dict[str, Any] | None:
        directory = self.root / skill.name
        body, entry_file = self._body(directory, skill)
        refs: list[dict[str, Any]] = []
        for rel in list(skill.scripts) + list(skill.tests) + list(skill.knowledge_refs):
            path = (self.root.parent / rel) if rel.startswith(("knowledge/", "docs/")) else (directory / rel)
            if path.is_file():
                refs.append({"path": str(path), "kind": _kind_of(rel),
                             "description": f"{rel} ({path.stat().st_size} bytes)"})
        return {
            "id": skill.name,
            "name": skill.name,
            "version": skill.version,
            "status": skill.status.value,
            "description": self._summary(skill),
            "entry_file": entry_file,
            # Example answers inside a skill body are placeholders, never answers.
            "body": redact_examples(body),
            "references": refs,
            "procedure": list(skill.procedure),
            "probe_questions": list(skill.probe_questions),
            "recommended_tools": list(skill.recommended_tools),
            "trigger_conditions": list(skill.trigger_conditions),
            "common_traps": list(skill.common_traps),
        }

    def _manifest(self, skill_id: str) -> SkillManifest | None:
        for path in sorted(self.root.rglob("SKILL.yaml")):
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                skill = SkillManifest(**data)
            except Exception:  # noqa: BLE001
                continue
            if skill.name == skill_id or path.parent.name == skill_id:
                return skill
        return None

    @staticmethod
    def _body(directory: Path, skill: SkillManifest) -> tuple[str, str]:
        for name in ENTRY_FILES:
            path = directory / name
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                if len(text) > MAX_BODY_CHARS:
                    text = text[:MAX_BODY_CHARS] + "\n...[skill body truncated]"
                return text, name
        # A manifest without a body file still has usable structure.
        lines: list[str] = [f"# {skill.name} {skill.version}"]
        if skill.problem_pattern:
            lines.append(f"\n## 问题模式\n{skill.problem_pattern}")
        if skill.procedure:
            lines.append("\n## 步骤\n" + "\n".join(f"{i + 1}. {step}" for i, step in enumerate(skill.procedure)))
        if skill.probe_questions:
            lines.append("\n## 探针问题\n" + "\n".join(f"- {q}" for q in skill.probe_questions))
        if skill.common_traps:
            lines.append("\n## 常见陷阱\n" + "\n".join(f"- {t}" for t in skill.common_traps))
        if skill.limitations:
            lines.append("\n## 局限\n" + "\n".join(f"- {t}" for t in skill.limitations))
        return "\n".join(lines), "SKILL.yaml"

    @staticmethod
    def _summary(skill: SkillManifest) -> str:
        if skill.problem_pattern:
            summary = skill.problem_pattern.strip().splitlines()[0][:200]
        elif skill.probe_questions:
            summary = skill.probe_questions[0][:200]
        else:
            summary = f"{skill.name} {skill.version}"
        triggers = [str(t).strip() for t in skill.trigger_conditions if str(t).strip()][:6]
        if triggers:
            summary += " | 触发: " + " / ".join(triggers)
        return summary[:300]


def _kind_of(rel: str) -> str:
    if rel.startswith("knowledge/") or rel.startswith("docs/"):
        return "knowledge"
    if "/tests/" in rel or rel.startswith("tests/"):
        return "test"
    if "/scripts/" in rel or rel.startswith("scripts/"):
        return "script"
    return "reference"
