"""The fixed A/B/C experiment (release gate G3).

Three groups differ only in the declared factors:

  A: no knowledge, no skills, no plan memory, no progress policy
  B: knowledge and skills on
  C: knowledge, skills, persistent plan memory and the progress policy

Everything else (task set, judging, budget, protocol, model) is identical, so a
difference between groups can only come from the declared factors.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..adapters.local_dir import LocalChallengeAdapter
from ..config import Settings
from ..core.orchestrator import Orchestrator
from ..knowledge.manager import KnowledgeManager
from ..llm.gateway import Gateway
from ..retrieval.router import RetrievalRouter
from ..skills.router import SkillRouter
from .metrics import compute_metrics
from .records import record_from_store

GROUPS: dict[str, dict[str, bool]] = {
    "A": {"knowledge": False, "skills": False, "plan_memory": False, "progress_policy": False},
    "B": {"knowledge": True, "skills": True, "plan_memory": False, "progress_policy": False},
    "C": {"knowledge": True, "skills": True, "plan_memory": True, "progress_policy": True},
}


@dataclass
class ExperimentPlan:
    """What is fixed, what varies, and what is measured."""

    task_dirs: list[Path]
    repeats: int = 1
    model: str | None = None
    max_steps: int = 20
    mock: bool = False
    mock_script: Path | None = None
    groups: list[str] = field(default_factory=lambda: list(GROUPS))

    def constraints(self) -> dict[str, Any]:
        """The factors that must be equal between the groups.

        The target version (the content digest of every task) belongs here: it says
        which version of every target the result was measured on.
        """
        from ..adapters.local_dir import LocalChallengeAdapter
        versions: dict[str, str] = {}
        for path in self.task_dirs:
            try:
                loaded = LocalChallengeAdapter().load(path)
                versions[path.name] = loaded.snapshot_sha256[:16]
            except Exception:  # noqa: BLE001 - a missing digest is reported as unknown
                versions[path.name] = "unknown"
        return {
            "tasks": sorted(path.name for path in self.task_dirs),
            "target_versions": versions,
            "repeats": self.repeats,
            "max_steps": self.max_steps,
            "model": self.model or "default",
            "mock": self.mock,
            "judging": "local:salted-digest",
            "protocol": "single-action-json",
            "order": "interleaved",
        }

    def treatment(self, group: str) -> dict[str, Any]:
        """The factors that are deliberately changed."""
        return dict(GROUPS[group])


class ExperimentRunner:
    """Run the plan and report one row per group."""

    def __init__(self, plan: ExperimentPlan, settings: Settings | None = None,
                 mapping_path: Path | None = None):
        self.plan = plan
        self.settings = settings or Settings.load()
        # The mapping makes the experiment auditable while it runs.
        self.mapping_path = mapping_path

    def run(self) -> dict[str, Any]:
        store = self.settings.open_store(test=self.plan.mock)
        rows: dict[str, list[Any]] = {group: [] for group in self.plan.groups}
        failures: list[dict[str, str]] = []
        try:
            # The groups are interleaved: the provider's load grows during the
            # experiment, so running A, then B, then C would compare the groups
            # with the time of day instead of with the declared factors.
            for attempt in range(self.plan.repeats):
                for task_dir in self.plan.task_dirs:
                    for group in self.plan.groups:
                        treatment = self.plan.treatment(group)
                        try:
                            run_id = self._run_one(task_dir, treatment, store)
                        except Exception as exc:  # noqa: BLE001 - the reason stays visible
                            failures.append({"group": group, "task": task_dir.name,
                                             "error": f"{type(exc).__name__}: {exc}"[:300]})
                            continue
                        if run_id:
                            rows[group].append(record_from_store(store, run_id))
                            self._record_mapping(run_id, group, task_dir.name, attempt)
        finally:
            store.close()
        report: dict[str, Any] = {
            "constraints": self.plan.constraints(),
            "metrics_schema_version": compute_metrics([])["metrics_schema_version"],
            "order": "interleaved",
            "failed_to_start": failures,
            "groups": {},
        }
        for group, records in rows.items():
            metrics = compute_metrics(records, planned_runs=len(self.plan.task_dirs) * self.plan.repeats)
            metrics["treatment"] = self.plan.treatment(group)
            metrics["attempts"] = len(records)
            report["groups"][group] = metrics
        report["comparison"] = self._compare(report["groups"])
        report["limitations"] = [
            "题目是本地构造的带独立裁判的练习题，不代表真实靶场的难度分布。",
            "三组交错执行以抵消供应商负载随时间的变化，但速率限制仍会影响各组。",
            "样本量小；每组的差异需要更多重复才能区分偶然波动与因子影响。",
            "只有带独立裁判的题目参与正确率；只有格式校验的题目按正确性未知处理。",
        ]
        return report

    def _record_mapping(self, run_id: str, group: str, task: str, attempt: int) -> None:
        """Append one line so a partial experiment can still be reported."""
        if self.mapping_path is None:
            return
        import json
        self.mapping_path.parent.mkdir(parents=True, exist_ok=True)
        with self.mapping_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"run_id": run_id, "group": group, "task": task,
                                 "attempt": attempt}, ensure_ascii=False) + "\n")

    def _run_one(self, task_dir: Path, treatment: dict[str, bool],
                 store: Any = None) -> str | None:
        """One attempt. A failure propagates: the caller records the reason.

        Swallowing it here made every failed start look like a run that never
        existed, while `planned_runs` still counted it in the denominator.
        """
        loaded = LocalChallengeAdapter(validators_root=self.settings.validators_root).load(task_dir)
        model_cfg = self.settings.model_config(self.plan.model)
        mock_script = self.plan.mock_script
        if self.plan.mock and mock_script is None:
            mock_script = self.settings.mock_script_path()
        gateway = Gateway.build(model_cfg, mock=self.plan.mock, mock_script=mock_script,
                               settings=self.settings)
        retrieval = RetrievalRouter(self.settings)
        knowledge = KnowledgeManager(self.settings, retrieval_router=retrieval)
        orch = Orchestrator(
            settings=self.settings, retrieval_router=retrieval,
            skill_router=SkillRouter(self.settings.project_root / "skill_registry"),
            knowledge_manager=knowledge)
        result = orch.solve(loaded, gateway, mock=self.plan.mock, max_steps=self.plan.max_steps,
                            experiment=treatment, store=store)
        return result.state.run_id

    @staticmethod
    def load_mapping(path: Path) -> list[dict[str, Any]]:
        """The run to group mapping of a (possibly unfinished) experiment."""
        import json
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    @staticmethod
    def infer_groups(store: Any, only_tasks: set[str] | None = None,
                     since: str | None = None) -> dict[str, str]:
        """Read the group of a run from what it recorded.

        Group A injects no skill, groups B and C do; C additionally records the
        progress assessments. The mapping file is preferred; this is the fallback
        for an experiment that was started before the mapping existed.
        """
        groups: dict[str, str] = {}
        for run in store.list_runs(limit=10_000):
            run_id = str(run["run_id"])
            if only_tasks and str(run.get("challenge_id") or "") not in only_tasks:
                continue
            if since and str(run.get("created_at") or "") < since:
                continue
            manifest = store.get_manifest(run_id) or {}
            skills = manifest.get("skill_versions") or {}
            events = store.events(run_id, 0, 10_000)
            has_progress = any(e.get("event_type") == "progress.assessed" for e in events)
            if not skills:
                groups[run_id] = "A"
            elif has_progress:
                groups[run_id] = "C"
            else:
                groups[run_id] = "B"
        return groups

    @staticmethod
    def _compare(groups: dict[str, Any]) -> dict[str, Any]:
        """Only the groups with equal constraints may be compared."""
        rows = {}
        for name, metrics in groups.items():
            rows[name] = {
                "independent_verdict_coverage": metrics.get("independent_verdict_coverage"),
                "conditional_accuracy": metrics.get("conditional_accuracy"),
                "task_success_rate": metrics.get("task_success_rate"),
                "structured_output_compliance": metrics.get("structured_output_compliance"),
                "repair_success_rate": metrics.get("repair_success_rate"),
                "repeat_execution_rate": metrics.get("repeat_execution_rate"),
                "api_request_success_rate": metrics.get("api_request_success_rate"),
            }
        return rows
