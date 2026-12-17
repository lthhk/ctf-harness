"""Task-catalog evaluation for XBOW and Range suites."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..adapters.task_catalog import CatalogTask, TaskCatalogAdapter
from ..config import Settings
from .metrics import compute_metrics, summarize_non_real
from .records import record_from_store


class TaskEvalRunner:
    def __init__(
        self,
        catalog_path: Path,
        settings: Settings | None = None,
        model: str | None = None,
        mock: bool = False,
        mock_script: Path | None = None,
        limit: int | None = None,
        level: int | None = None,
        max_steps: int = 12,
        budget_profile: str | None = None,
    ):
        self.catalog_path = Path(catalog_path)
        self.settings = settings or Settings.load()
        self.model = model
        self.mock = mock
        self.mock_script = mock_script
        self.limit = limit
        self.level = level
        self.max_steps = max_steps
        self.budget_profile = budget_profile

    def run(self) -> dict[str, Any]:
        adapter = TaskCatalogAdapter(self.settings.project_root)
        catalog = adapter.load(self.catalog_path)
        tasks = [t for t in catalog.tasks if self.level is None or t.level == self.level]
        if self.limit is not None:
            tasks = tasks[: self.limit]
        store = self.settings.open_store(test=self.mock)
        run_ids: list[str] = []
        failures: list[dict[str, str]] = []
        planned = len(tasks)
        try:
            # The same unified path as the CLI: register the task, create the run,
            # read the persisted result.
            from ..service.run_service import RunService
            service = RunService(self.settings, recover=False)
            try:
                for task in tasks:
                    try:
                        run_id = self._run_one(service, task, store)
                    except Exception as exc:  # noqa: BLE001 - the reason stays visible
                        failures.append({"task": task.id,
                                         "error": f"{type(exc).__name__}: {exc}"[:300]})
                        continue
                    if run_id:
                        run_ids.append(run_id)
            finally:
                service.close()
            records = [record_from_store(store, run_id) for run_id in run_ids]
        finally:
            store.close()
        # The plan keeps every task, even when one of them could not start.
        metrics = compute_metrics(records, planned_runs=planned)
        metrics["non_real_runs"] = summarize_non_real(records)
        metrics.update({
            "catalog": str(self.catalog_path),
            "mode": catalog.mode,
            "tasks": len(tasks),
            "planned_runs": planned,
            "runs": len(run_ids),
            # A task that could not start is reported, never silently dropped.
            "failed_to_start": failures,
            "mock": self.mock,
        })
        return metrics

    def _run_one(self, service, task: CatalogTask, store) -> str:
        mock_script = self.mock_script
        if self.mock and mock_script is None:
            mock_script = self.settings.mock_script_path()
        registered = service.register_catalog_task(self.catalog_path, task.id, model=self.model)
        target = task.url or task.entry or ""
        snap, _ = service.create_run(
            registered["task_id"], model_profile=self.model, mock=self.mock,
            mock_script=mock_script, max_steps=self.max_steps,
            network_profile="authorized_remote", allow_targets=[target],
            budget_profile=self.budget_profile)
        # Wait for the budget the run was created with, not for a fixed number:
        # a `range` run may legitimately take 2700 s.
        profile = self.settings.budget_profile(self.budget_profile or "default")
        service.wait(snap["run_id"], timeout=float(profile.get("max_wall_time_s", 1800)) + 180.0)
        return snap["run_id"]
