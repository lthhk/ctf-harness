"""Evaluation service: batches of real-model runs and the §10.2 metrics (design doc §10).

A batch freezes the configuration it was created with, so two batches are only
comparable when their frozen digests match. Member runs are created through the
RunService, so they are ordinary runs in the ordinary repository.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ..evaluation.metrics import RunRecord, compute_metrics, summarize_non_real
from ..evaluation.records import record_from_store
from ..storage.repository import TERMINAL_STATUSES, RunStore
from .run_service import InvalidArgument, NotFound, RunService, Unavailable


@dataclass
class EvaluationBatch:
    batch_id: str
    dataset_version: str
    frozen_config_digest: str
    status: str = "running"
    member_run_ids: list[str] = field(default_factory=list)
    created_at: str = ""
    finished_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id, "dataset_version": self.dataset_version,
            "frozen_config_digest": self.frozen_config_digest, "status": self.status,
            "member_run_ids": list(self.member_run_ids), "created_at": self.created_at,
            "finished_at": self.finished_at,
        }


def config_digest(config: dict[str, Any]) -> str:
    """A stable digest of the frozen experiment configuration."""
    return "sha256:" + hashlib.sha256(
        json.dumps(config, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()


def experiment_fingerprints(constraints: dict[str, Any], treatment: dict[str, Any],
                            run_actual: dict[str, Any] | None = None) -> dict[str, Any]:
    """Three separate fingerprints for a comparable experiment.

    The constraints digest covers what must stay equal (task set, judging, budget,
    initial state, repeat count, infrastructure rules). The treatment digest
    covers what was deliberately changed (knowledge, skills, model, strategy). The
    run digest covers what actually happened. Comparing runs requires equal
    constraints, not equal treatment digests.
    """
    return {
        "constraints_digest": config_digest(constraints),
        "treatment_digest": config_digest(treatment),
        "run_digest": config_digest(run_actual or {}),
    }


TERMINAL_SLOT_STATES = ("completed", "failed", "cancelled")


class EvaluationService:
    def __init__(self, service: RunService):
        self.service = service
        self.settings = service.settings

    # ---------- batches ----------
    def create_batch(self, dataset_version: str, config: dict[str, Any],
                     task_ids: list[str], repeats: int = 1,
                     model_profile: str | None = None,
                     budget_profile: str | None = None,
                     thinking_override: bool | None = None) -> EvaluationBatch:
        if not task_ids:
            raise InvalidArgument("an evaluation batch needs at least one task")
        if repeats < 1:
            raise InvalidArgument("repeats must be >= 1")
        # A missing backend is a precondition of the whole batch, not a slot failure.
        effective = self.settings.build_effective_config(model=model_profile,
                                                         thinking=thinking_override)
        if effective.credentials == "missing":
            raise Unavailable("model credentials are not configured (LLM_API_KEY / LLM_BASE_URL)",
                              "model_not_configured")
        digest = config_digest(config)
        batch_id = f"B-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
        store = self.service.store("real_model")
        # The plan is written first: ten planned attempts stay ten slots even when
        # one of them fails to start.
        slots: list[dict[str, Any]] = []
        attempt_index = 0
        for task_id in task_ids:
            for _ in range(repeats):
                slots.append({
                    "slot_id": f"S-{attempt_index:03d}",
                    "task_id": task_id,
                    "task_version": dataset_version,
                    "attempt_index": attempt_index,
                    "planned_config_digest": digest,
                    "slot_status": "planned",
                    "run_id": None,
                    "started_at": None,
                    "finished_at": None,
                    "error_reason": None,
                    "replacement_for": None,
                })
                attempt_index += 1
        store.create_evaluation_batch(batch_id, dataset_version, digest, "running", [])
        store.create_evaluation_slots(batch_id, slots)
        member_ids: list[str] = []
        for slot in slots:
            try:
                snap, _ = self.service.create_run(
                    slot["task_id"], model_profile=model_profile, budget_profile=budget_profile,
                    parent_run_id=None,
                    request_id=f"{batch_id}:{slot['task_id']}:{slot['slot_id']}")
                member_ids.append(snap["run_id"])
                store.update_evaluation_slot(
                    batch_id, slot["slot_id"], slot_status="running", run_id=snap["run_id"],
                    started_at=datetime.now().astimezone().isoformat())
            except Exception as exc:  # noqa: BLE001 - a failed start keeps its slot
                store.update_evaluation_slot(
                    batch_id, slot["slot_id"], slot_status="failed",
                    error_reason=f"{type(exc).__name__}: {exc}"[:400],
                    finished_at=datetime.now().astimezone().isoformat())
        # The batch keeps the planned members; the member rows are attached once the
        # runs are committed.
        store.update_evaluation_batch_members(batch_id, member_ids)
        store.attach_batch_members(batch_id, member_ids)
        return EvaluationBatch(batch_id=batch_id, dataset_version=dataset_version,
                                frozen_config_digest=digest, member_run_ids=member_ids,
                                created_at=datetime.now().astimezone().isoformat())

    def slots(self, batch_id: str) -> list[dict[str, Any]]:
        """The plan of a batch: every planned attempt with its own state.

        A slot is only "running" while its run is. Nothing wrote a terminal state
        when a run finished, so every batch read as running forever and the
        console never left that state.
        """
        store = self.service.store("real_model")
        rows = store.evaluation_slots(batch_id)
        for row in rows:
            if str(row.get("slot_status") or "") != "running":
                continue
            run_id = str(row.get("run_id") or "")
            if not run_id:
                continue
            try:
                snap = store.snapshot(run_id)
            except Exception:  # noqa: BLE001 - the run is not committed yet
                continue
            status = str(snap.get("status") or "")
            if status not in TERMINAL_STATUSES:
                continue
            # `failed` means the attempt could not start; a run that reached a
            # terminal state is a completed attempt whatever its verdict was -
            # the outcome lives in the run record.
            store.update_evaluation_slot(
                batch_id, str(row["slot_id"]), slot_status="completed",
                finished_at=datetime.now().astimezone().isoformat())
            row["slot_status"] = "completed"
        return rows

    def batch_status(self, batch_id: str) -> str:
        """A batch is only finished when every slot reached a terminal state."""
        slots = self.slots(batch_id)
        if not slots:
            return "running"
        states = [str(slot["slot_status"]) for slot in slots]
        if any(state == "running" or state == "planned" for state in states):
            return "running"
        if all(state == "cancelled" for state in states):
            return "cancelled"
        if all(state == "completed" for state in states):
            return "completed"
        return "completed_with_errors"

    def replace_slot(self, batch_id: str, slot_id: str, task_id: str | None = None) -> dict[str, Any]:
        """A replacement creates a new run; the old run and slot stay untouched."""
        slots = {slot["slot_id"]: slot for slot in self.slots(batch_id)}
        if slot_id not in slots:
            raise NotFound(f"evaluation slot not found: {slot_id}")
        original = slots[slot_id]
        store = self.service.store("real_model")
        new_slot_id = f"{slot_id}-R1"
        snap, _ = self.service.create_run(
            task_id or original["task_id"], parent_run_id=None,
            request_id=f"{batch_id}:{original['task_id']}:{new_slot_id}")
        store.create_evaluation_slots(batch_id, [{
            "slot_id": new_slot_id,
            "task_id": task_id or original["task_id"],
            "task_version": original["task_version"],
            "attempt_index": int(original["attempt_index"]),
            "planned_config_digest": original["planned_config_digest"],
            "slot_status": "running",
            "run_id": snap["run_id"],
            "started_at": datetime.now().astimezone().isoformat(),
            "finished_at": None,
            "error_reason": None,
            "replacement_for": slot_id,
        }])
        return {"slot_id": new_slot_id, "run_id": snap["run_id"], "replacement_for": slot_id}

    def batches(self) -> list[dict[str, Any]]:
        return self.service.store("real_model").evaluation_batches()

    def batch_detail(self, batch_id: str) -> dict[str, Any]:
        """The plan of a batch and what became of every planned slot.

        The slot list is the plan: a planned attempt that never started is
        still a slot, and it says why.
        """
        batch = self.batch(batch_id)
        slots = self.slots(batch_id)
        store = self.service.store("real_model")
        planned = len(slots)
        started = sum(1 for slot in slots if slot.get("run_id"))
        failed = sum(1 for slot in slots if slot.get("slot_status") == "failed")
        members: list[dict[str, Any]] = []
        for slot in slots:
            run_id = slot.get("run_id")
            member: dict[str, Any] = {
                "slot_id": slot.get("slot_id"),
                "task_id": slot.get("task_id"),
                "attempt_index": slot.get("attempt_index"),
                "slot_status": slot.get("slot_status"),
                "run_id": run_id,
                "started_at": slot.get("started_at"),
                "finished_at": slot.get("finished_at"),
                "error_reason": slot.get("error_reason"),
                "replacement_for": slot.get("replacement_for"),
            }
            if run_id:
                try:
                    snap = store.snapshot(run_id)
                except Exception:  # noqa: BLE001 - a missing run keeps its slot
                    member["status"] = "UNKNOWN"
                else:
                    member.update({
                        "status": snap.get("status"),
                        "verification_status": snap.get("verification_status"),
                        "stop_code": snap.get("stop_code"),
                        "challenge_id": snap.get("challenge_id"),
                    })
            members.append(member)
        metrics = self.metrics(batch_id, planned_runs=planned)
        return {
            "batch": batch.to_dict(),
            "status": self.batch_status(batch_id),
            "plan": {
                "planned_slots": planned,
                "started": started,
                "not_started": planned - started,
                "failed": failed,
            },
            "slots": members,
            "metrics": metrics,
            "metrics_schema_version": metrics.get("metrics_schema_version"),
            "scoring": metrics.get("scoring"),
        }

    def compare_batches(self, batch_ids: list[str]) -> dict[str, Any]:
        """Compare batches and state why they are (or are not) comparable.

        Two batches are only directly comparable when their frozen
        configuration digest matches. A different digest is not an error, it
        is a different treatment — the reason is reported, not hidden.
        """
        if not batch_ids:
            raise InvalidArgument("comparison needs at least one batch")
        batches = [self.batch(batch_id) for batch_id in batch_ids]
        digests = {batch.frozen_config_digest for batch in batches}
        reasons: list[str] = []
        if len(digests) > 1:
            reasons.append("批次的冻结配置摘要不同：处理的差异是本次比较的自变量，指标差异不能只归因于一个因素。")
        datasets = {batch.dataset_version for batch in batches}
        if len(datasets) > 1:
            reasons.append(f"数据集版本不同（{'、'.join(sorted(datasets))}），题目集合可能不一致。")
        # The scoring protocol decides what was judged: two batches judged by
        # different protocols do not produce comparable numbers.
        protocols: set[str] = set()
        for batch in batches:
            detail = self.batch_detail(batch.batch_id)
            scoring = detail.get("scoring") or {}
            protocols.add(str(scoring.get("version", "unknown")) + "/" + str(scoring.get("scope", "unknown")))
        if len(protocols) > 1:
            reasons.append(f"评分协议不同（{'、'.join(sorted(protocols))}），指标不可直接比较。")
        rows = []
        per_task: dict[str, dict[str, Any]] = {}
        for batch in batches:
            detail = self.batch_detail(batch.batch_id)
            metrics = detail["metrics"]
            rows.append({
                "batch_id": batch.batch_id,
                "dataset_version": batch.dataset_version,
                "frozen_config_digest": batch.frozen_config_digest,
                "status": detail["status"],
                "plan": detail["plan"],
                "metrics": {
                    "metrics_schema_version": metrics.get("metrics_schema_version"),
                    "scoring": metrics.get("scoring"),
                    "task_success_rate": metrics.get("task_success_rate"),
                    "conditional_accuracy": metrics.get("conditional_accuracy"),
                    "independent_verdict_coverage": metrics.get("independent_verdict_coverage"),
                    "structured_output_compliance": metrics.get("structured_output_compliance"),
                    "planned_runs": metrics.get("planned_runs"),
                    "runs": metrics.get("runs"),
                },
            })
            for slot in detail["slots"]:
                key = str(slot.get("task_id") or "")
                cell = per_task.setdefault(key, {"task_id": key, "batches": {}})
                cell["batches"][batch.batch_id] = {
                    "run_id": slot.get("run_id"),
                    "slot_status": slot.get("slot_status"),
                    "status": slot.get("status"),
                    "verification_status": slot.get("verification_status"),
                    "stop_code": slot.get("stop_code"),
                }
        return {
            "comparable": len(digests) == 1 and len(datasets) == 1 and len(protocols) == 1,
            "reasons": reasons,
            "baseline": batches[0].batch_id if batches else "",
            "batches": rows,
            "per_task": sorted(per_task.values(), key=lambda item: item["task_id"]),
            "metrics_schema_version": rows[0]["metrics"]["metrics_schema_version"] if rows else None,
        }

    def batch(self, batch_id: str) -> EvaluationBatch:
        row = self.service.store("real_model").evaluation_batch(batch_id)
        if row is None:
            raise NotFound(f"evaluation batch not found: {batch_id}")
        return EvaluationBatch(**row)

    # ---------- records ----------
    def record(self, store: RunStore, run_id: str) -> RunRecord:
        """Build one evaluated record from the repository, never from live objects."""
        return record_from_store(store, run_id)

    # ---------- metrics ----------
    def metrics(self, batch_id: str | None = None, planned_runs: int | None = None,
                challenge_id: str | None = None, test: bool = False) -> dict[str, Any]:
        """Metrics for one batch or for every run of a repository.

        The formal repository holds the real-model experiments; the test
        repository holds Mock runs, which the metrics report separately.
        """
        store = self.service.store("test" if test else "real_model")
        if batch_id:
            batch = self.batch(batch_id)
            run_ids = batch.member_run_ids
            planned = planned_runs if planned_runs is not None else len(run_ids)
        else:
            runs = store.list_runs(limit=10_000, challenge_id=challenge_id)
            run_ids = [r["run_id"] for r in runs]
            planned = planned_runs if planned_runs is not None else len(run_ids)
        # A member whose first row is not committed yet is not a failure: it is
        # a run that has not started. It stays out of the figures and the
        # planned count keeps its place in the denominator.
        records: list[RunRecord] = []
        for run_id in run_ids:
            try:
                records.append(self.record(store, run_id))
            except Exception:  # noqa: BLE001 - the run has not started yet
                continue
        result = compute_metrics(records, planned_runs=planned)
        result["non_real_runs"] = summarize_non_real(records)
        result["batch_id"] = batch_id
        return result

    def experiment_metrics(self, batches: list[str]) -> dict[str, Any]:
        """Compare batches; only batches with the same frozen digest are comparable."""
        groups: dict[str, list[str]] = {}
        for batch_id in batches:
            batch = self.batch(batch_id)
            groups.setdefault(batch.frozen_config_digest, []).append(batch_id)
        out: dict[str, Any] = {}
        for digest, batch_ids in groups.items():
            out[digest] = {
                "batches": batch_ids,
                "metrics": [self.metrics(b) for b in batch_ids],
            }
        out["comparable"] = len(groups) == 1
        return out
