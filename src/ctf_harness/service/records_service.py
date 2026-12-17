"""Records service: inspect, import and rebuild the derived projections.

Historical records keep their own origin. An imported run is never promoted to a
native run, and a projection is only rebuilt from facts that are still there.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from ..evaluation.metrics import METRICS_SCHEMA_VERSION, compute_metrics
from ..evaluation.records import record_from_store
from ..storage.legacy_import import LegacyImporter
from .run_service import NotFound, RunService


class RecordsService:
    """Everything that reads or repairs the stored records."""

    def __init__(self, service: RunService):
        self.service = service
        self.settings = service.settings

    # ---------- inspection ----------
    def inspect(self, test: bool = False) -> dict[str, Any]:
        """What is in the repository, grouped by origin and state."""
        store = self.service.store("test" if test else "real_model")
        runs = store.list_runs(limit=10_000)
        by_source: dict[str, int] = {}
        by_origin: dict[str, int] = {}
        by_status: dict[str, int] = {}
        missing_terminal = 0
        for run in runs:
            by_source[str(run.get("source", "native"))] = by_source.get(str(run.get("source")), 0) + 1
            origin = str(run.get("execution_origin", ""))
            by_origin[origin] = by_origin.get(origin, 0) + 1
            status = str(run.get("status", ""))
            by_status[status] = by_status.get(status, 0) + 1
            if status not in ("SUCCEEDED", "FAILED", "EXHAUSTED", "STOPPED", "CANCELLED", "INTERRUPTED"):
                missing_terminal += 1
        return {
            "runs": len(runs),
            "by_source": by_source,
            "by_execution_origin": by_origin,
            "by_status": by_status,
            "missing_terminal": missing_terminal,
            "events": sum(len(store.events(run["run_id"], 0, 10_000)) for run in runs[:200]),
        }

    # ---------- import ----------
    def import_legacy(self, runs_root: Path, dry_run: bool = False) -> dict[str, Any]:
        """Import the historical run directories. Mock runs stay excluded."""
        importer = LegacyImporter(runs_root, self.service.store(), self.settings.import_diagnostics_root)
        return importer.run(dry_run=dry_run)

    # ---------- projections ----------
    def rebuild_projections(self, test: bool = False) -> dict[str, Any]:
        """Recompute the derived fields of every run from the stored facts.

        Nothing is invented: a run without events keeps its missing state.
        """
        store = self.service.store("test" if test else "real_model")
        rebuilt = 0
        skipped = 0
        for run in store.list_runs(limit=10_000):
            run_id = str(run["run_id"])
            events = store.events(run_id, 0, 10_000)
            if not events:
                skipped += 1
                continue
            usage = store.usage_summary(run_id)
            # The terminal facts are derived from the events, not from the snapshot.
            terminal = {}
            for event in events:
                if event.get("event_type") in ("run.finished", "run.succeeded", "run.exhausted",
                                                "run.failed", "run.stopped", "run.cancelled"):
                    data = event.get("data") or event.get("payload") or {}
                    if data.get("status"):
                        terminal = {"status": str(data["status"]),
                                    "verification_status": str(data.get("verification") or "NOT_CHECKED"),
                                    "stop_code": data.get("stop_code")}
            update = {"usage": usage}
            if terminal:
                snap = store.snapshot(run_id)
                update["status"] = terminal.get("status") or snap.get("status")
                update["verification_status"] = (terminal.get("verification_status")
                                                or snap.get("verification_status"))
                if terminal.get("stop_code"):
                    update["stop_code"] = terminal["stop_code"]
            store.save_snapshot(run_id, **update)
            rebuilt += 1
        return {"rebuilt": rebuilt, "skipped_without_events": skipped}

    # ---------- metrics ----------
    def metrics(self, scope: str = "historical", test: bool = False) -> dict[str, Any]:
        """Recompute the metrics from the repository."""
        store = self.service.store("test" if test else "real_model")
        run_ids = [str(run["run_id"]) for run in store.list_runs(limit=10_000)]
        records = [record_from_store(store, run_id) for run_id in run_ids]
        result = compute_metrics(records, planned_runs=len(records))
        result["scope"] = scope
        result["metrics_schema_version"] = METRICS_SCHEMA_VERSION
        return result

    def revalidate(self, run_id: str) -> dict[str, Any]:
        """Judge a stored candidate again and append a new validation record.

        The original record is never rewritten: a later judgement is a new fact
        with its own time, judge version and target version.
        """
        from ..verify.flag_validator import LocalFlagValidator
        from ..verify.resolver import resolve_validator

        # The run may live in the formal or in the test repository.
        store, _ = self.service._store_for(run_id)
        snap = store.snapshot(run_id)
        candidates = store.candidates(run_id)
        if not candidates:
            raise NotFound(f"no candidate to revalidate for run {run_id}")
        candidate = candidates[-1]
        task_row = store.get_task(snap["task_id"]) if snap.get("task_id") else None
        target_version = str((task_row or {}).get("challenge_digest", ""))[:16]
        loaded = None
        if task_row:
            try:
                loaded = self.service._load_task_row(task_row)
            except Exception:  # noqa: BLE001 - the run's own snapshot is the fallback
                loaded = None
        snapshot = self._run_snapshot(run_id)
        if not target_version:
            target_version = str(snapshot.get("snapshot_sha256", ""))[:16]
        verdict = "unavailable"
        judge_version = "unknown"
        flag_spec = loaded.spec.flag if loaded is not None else None
        judge_spec = loaded.spec if loaded is not None else None
        if flag_spec is None and snapshot.get("flag"):
            # The run keeps the public flag contract, so it can be judged again.
            from ..models.challenge import ChallengeSpec, FlagSpec
            from ..models.challenge import RuntimeSpec
            judge_spec = ChallengeSpec(
                challenge_id=str(snapshot.get("challenge_id", "unknown")),
                title=str(snapshot.get("title", "")),
                flag=FlagSpec(format_regex=str(snapshot["flag"].get("format_regex", "")),
                              validator_ref=str(snapshot["flag"].get("validator_ref", ""))),
                runtime=RuntimeSpec(
                    kind=str((snapshot.get("runtime") or {}).get("kind", "static")),
                    profile=str((snapshot.get("runtime") or {}).get("profile", "base")),
                    network_profile=str((snapshot.get("runtime") or {}).get("network_profile", "offline")),
                ),
            )
            flag_spec = judge_spec.flag
        if flag_spec is not None:
            binding = resolve_validator(judge_spec, local_validator=LocalFlagValidator(
                validators_root=self.settings.validators_root))
            if binding.kind != "none" and binding.validator is not None:
                judge_version = str(getattr(binding.validator, "version", "unknown"))
                result = binding.validator.validate(
                    candidate.get("candidate_value", ""), binding.ref, run_id,
                    f"RV-{run_id}-1", format_regex=flag_spec.format_regex)
                verdict = str(result.status)
        record = {
            "validation_id": f"RV-{run_id}-1",
            "candidate_hash": candidate.get("candidate_hash", ""),
            "kind": "revalidation",
            "validator_version": judge_version,
            "verdict": verdict,
            "trace": "rejudged",
            "rejections": 0,
        }
        # The new judgement is an event: the original record stays untouched.
        from ..models.events import EventType
        store.append_event(run_id, EventType.validation_recorded, record)
        return {
            "run_id": run_id,
            "validation_id": record["validation_id"],
            "verdict": verdict,
            "judge_version": judge_version,
            "target_version": target_version,
            "evaluated_at": datetime.now().astimezone().isoformat(),
            "note": "事后复判：新增验证记录，不改写原始判定",
        }

    def _run_snapshot(self, run_id: str) -> dict[str, Any]:
        """The public challenge snapshot the run recorded."""
        import json
        for root in (self.settings.runs_root, self.settings.test_root,
                     self.settings.legacy_runs_root):
            path = root / run_id / "challenge_snapshot.json"
            if not path.is_file():
                continue
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - a broken snapshot stays missing
                return {}
        return {}

    def run_detail(self, run_id: str) -> dict[str, Any]:
        """One run with its events, candidates and usage."""
        store = self.service.store()
        try:
            snap = store.snapshot(run_id)
        except Exception as exc:  # noqa: BLE001
            raise NotFound(f"run not found: {run_id}") from exc
        return {
            "snapshot": snap,
            "candidates": store.candidates(run_id),
            "usage": store.usage_summary(run_id),
            "events": store.events(run_id, 0, 10_000),
        }
