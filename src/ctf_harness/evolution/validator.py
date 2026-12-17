"""Skill candidate validator: static checks + sandbox test (design doc §4.7.6E)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..skills.lint import lint_skill
from ..models.skill import SkillManifest, SkillStatus

import yaml


class SkillValidator:
    def static_check(self, candidate_dir: Path) -> dict[str, Any]:
        return lint_skill(candidate_dir)

    def sandbox_test(self, candidate_dir: Path) -> dict[str, Any]:
        """Run referenced test scripts in a confined local subprocess.
        Tests must not touch network, host secrets, or validator data."""
        from ..sandbox.local_runtime import LocalSubprocessRuntime
        manifest_path = candidate_dir / "SKILL.yaml"
        if not manifest_path.exists():
            return {"ok": False, "detail": "missing SKILL.yaml"}
        skill = SkillManifest(**(yaml.safe_load(manifest_path.read_text()) or {}))
        if not skill.tests:
            return {"ok": True, "detail": "no tests declared (static only)"}
        runtime = LocalSubprocessRuntime(
            workspace_root=candidate_dir.resolve(),
            secret_names=["LLM_API_KEY", "CTFD_TOKEN", "EMBED_API_KEY"],
        )
        results = []
        for test_rel in skill.tests:
            test_path = candidate_dir / test_rel
            if not test_path.exists():
                results.append({"test": test_rel, "ok": False, "detail": "missing"})
                continue
            outcome = runtime.run(["python3", test_rel], cwd=".", timeout_seconds=60)
            results.append({"test": test_rel, "ok": outcome.status.value == "ok" and outcome.exit_code == 0,
                            "detail": outcome.stderr.decode("utf-8", errors="replace")[:300]})
        return {"ok": all(r["ok"] for r in results), "tests": results}
