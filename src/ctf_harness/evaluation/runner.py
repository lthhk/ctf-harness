"""Evaluation runner: suite runs land in the repository, metrics are computed from it (design doc §10).

A suite run is an ordinary run: it goes through the same Orchestrator, the same
event log and the same repository. The metrics are then derived from the stored
records, so nothing is computed from an in-memory shortcut.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from ..config import Settings
from .metrics import compute_metrics, summarize_non_real
from .records import record_from_store


class EvalRunner:
    def __init__(self, suite_dir: Path, settings: Settings | None = None):
        self.suite_dir = suite_dir
        self.settings = settings or Settings.load()

    def run(self, k: int = 1, mock: bool = True) -> dict[str, Any]:
        """Independent runs per challenge; pass@k needs n >= k repetitions.

        A suite run is an ordinary run: it goes through the same service path as
        the CLI and the web console, so the metrics are read from the repository.
        """
        from ..service.run_service import RunService

        challenges = sorted(self.suite_dir.glob("*/challenge.yaml")) if self.suite_dir.exists() else []
        store = self.settings.open_store(test=mock)
        wait_s = float(self.settings.budget_profile("default").get("max_wall_time_s", 1800)) + 180.0
        run_ids: list[str] = []
        service = RunService(self.settings, recover=False)
        try:
            for cfg_path in challenges:
                challenge_dir = cfg_path.parent
                task = service.register_task(challenge_dir)
                for _ in range(k):
                    mock_script = self.settings.mock_script_path() if mock else None
                    snap, _ = service.create_run(task["task_id"], mock=mock, mock_script=mock_script)
                    service.wait(snap["run_id"], timeout=wait_s)
                    run_ids.append(snap["run_id"])
            records = [self._record(store, run_id) for run_id in run_ids]
        finally:
            service.close()
            store.close()

        metrics = compute_metrics(records, planned_runs=len(records))
        metrics["non_real_runs"] = summarize_non_real(records)
        metrics["total_runs"] = len(records)
        metrics["challenges"] = len(challenges)
        metrics["repeats"] = k
        return metrics

    @staticmethod
    def _record(store, run_id: str):
        return record_from_store(store, run_id)
