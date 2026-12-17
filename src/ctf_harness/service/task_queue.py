"""Running several tasks one after another.

Two runs at once compete for the same model endpoint and the same account
budget, so the queue runs them one by one: the next task starts when the
previous run has finished.  The wait is not only inside this process - a run
that another process started is waited for as well, so the queue keeps the
"one run at a time" rule even when the console and the CLI are used together.

The settings live in `config/policy.yaml` under `task_queue`.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import Settings
from .run_service import Conflict, InvalidArgument, RunService

#: A run in one of these states is still going.
ACTIVE_STATUSES = ("QUEUED", "RUNNING", "SOLVING", "STARTING")


class TaskQueue:
    """The queue of the console process."""

    def __init__(self, service: RunService, settings: Settings):
        self.service = service
        self.settings = settings
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._state: dict[str, Any] = {"status": "idle", "items": [], "current": None,
                                       "started_at": "", "finished_at": "", "last": {}}
        self._stop = False
        self._state_path = Path(settings.runtime_root) / "task_queue.json"
        self._state = self._read_state()

    # ---------- configuration ----------
    def config(self) -> dict[str, Any]:
        """The queue settings from the policy file."""
        raw = self.settings.policy.get("task_queue", {}) or {}
        return {
            "enabled": bool(raw.get("enabled", True)),
            "max_tasks": int(raw.get("max_tasks", 20)),
            "stop_on_failure": bool(raw.get("stop_on_failure", False)),
            "timeout_per_task_s": int(raw.get("timeout_per_task_s", 3600)),
        }

    # ---------- state ----------
    def status(self) -> dict[str, Any]:
        with self._lock:
            state = dict(self._state)
        state["items"] = [dict(item) for item in state.get("items", [])]
        state["config"] = self.config()
        state["running"] = bool(self._thread is not None and self._thread.is_alive())
        return state

    # ---------- the record on disk ----------
    def _read_state(self) -> dict[str, Any]:
        """The queue of the last console process.

        A queue that was running when the process died cannot be resumed - its
        runs died with it - so the record of its tasks is dropped and only the
        summary of how it ended stays.
        """
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"status": "idle", "items": [], "current": None,
                    "started_at": "", "finished_at": "", "last": {}}
        if not isinstance(data, dict):
            return {"status": "idle", "items": [], "current": None,
                    "started_at": "", "finished_at": "", "last": {}}
        state = {"status": "idle", "items": [], "current": None,
                 "started_at": str(data.get("started_at") or ""),
                 "finished_at": str(data.get("finished_at") or ""),
                 "last": data.get("last") if isinstance(data.get("last"), dict) else {}}
        if str(data.get("status") or "") == "running":
            state["status"] = "interrupted"
            state["last"] = {**state["last"], "interrupted": True}
        return state

    def _save_state(self) -> None:
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            self._state_path.write_text(json.dumps(self._state, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
        except OSError:
            pass  # the queue runs either way; the record is a convenience

    # ---------- control ----------
    def start(self, task_ids: list[str], model_profile: str | None = None,
              budget_profile: str | None = None,
              thinking_override: bool | None = None,
              mock: bool = False) -> dict[str, Any]:
        """Queue the tasks; they run one after another."""
        cfg = self.config()
        if not cfg["enabled"]:
            raise InvalidArgument("the task queue is disabled "
                                  "(task_queue.enabled in config/policy.yaml)")
        ids = [str(task_id).strip() for task_id in task_ids if str(task_id).strip()]
        if not ids:
            raise InvalidArgument("the queue needs at least one task")
        if len(ids) > cfg["max_tasks"]:
            raise InvalidArgument(f"the queue takes at most {cfg['max_tasks']} tasks")
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise Conflict("a queue is already running", "queue_running")
            self._state = {
                "status": "running",
                "items": [{"index": index, "task_id": task_id, "challenge_id": "",
                           "run_id": "", "status": "pending", "verification_status": "",
                           "stop_code": "", "error": ""}
                          for index, task_id in enumerate(ids)],
                "current": None,
                "started_at": datetime.now().astimezone().isoformat(),
                "finished_at": "",
            }
            self._state["last"] = {}
            self._save_state()
            self._thread = threading.Thread(
                target=self._run, name="task-queue", daemon=True,
                args=(ids, model_profile, budget_profile, thinking_override, cfg, mock))
            self._thread.start()
        return self.status()

    def clear(self) -> dict[str, Any]:
        """Drop the record of the queue.

        The runs it made keep their own records; only the queue's own state
        goes away.
        """
        with self._lock:
            self._state["items"] = []
            self._state["current"] = None
            self._state["last"] = {}
            self._state["status"] = "idle"
            self._state["started_at"] = ""
            self._state["finished_at"] = ""
            self._save_state()
        return self.status()

    def stop(self) -> dict[str, Any]:
        """Ask the queue to stop after the task that is running."""
        with self._lock:
            self._stop = True
        return self.status()

    # ---------- the loop ----------
    def _run(self, task_ids: list[str], model_profile: str | None,
             budget_profile: str | None, thinking_override: bool | None,
             cfg: dict[str, Any], mock: bool = False) -> None:
        for index, task_id in enumerate(task_ids):
            if cfg["stop_on_failure"] and self._failed(index):
                self._skip_rest(index, "the queue stopped after a failure")
                break
            if self._stop_requested():
                self._finish_item(index, {"status": "skipped", "error": "the queue was stopped"})
                continue
            self._update(index, {"status": "starting", "task_id": task_id})
            try:
                task = self.service.store().get_task(task_id)
                self._update(index, {"challenge_id": str(task.get("challenge_id") or "")})
            except Exception:  # noqa: BLE001 - the run reports the missing task
                pass
            # Another process may be solving something right now.
            self._update(index, {"status": "waiting"})
            self._wait_for_other_runs(cfg["timeout_per_task_s"])
            if self._stop_requested():
                self._finish_item(index, {"status": "skipped", "error": "the queue was stopped"})
                continue
            try:
                snapshot, _ = self.service.create_run(
                    task_id, model_profile=model_profile, budget_profile=budget_profile,
                    thinking_override=thinking_override, mock=mock)
            except Exception as exc:  # noqa: BLE001 - a failed start is a result, not a crash
                self._finish_item(index, {"status": "failed",
                                          "error": f"{type(exc).__name__}: {exc}"[:300]})
                if cfg["stop_on_failure"]:
                    break
                continue
            run_id = str(snapshot["run_id"])
            self._update(index, {"status": "running", "run_id": run_id})
            final = self.service.wait(run_id, timeout=cfg["timeout_per_task_s"])
            status = str(final.get("status") or "")
            verification = str(final.get("verification_status") or "")
            if final.get("active"):
                self._finish_item(index, {"status": "timeout", "run_id": run_id,
                                          "verification_status": verification,
                                          "error": f"the task did not finish within "
                                                   f"{cfg['timeout_per_task_s']}s"})
            elif verification == "VERIFIED":
                self._finish_item(index, {"status": "done", "run_id": run_id,
                                          "verification_status": verification})
            else:
                self._finish_item(index, {"status": "failed", "run_id": run_id,
                                          "verification_status": verification,
                                          "stop_code": str(final.get("stop_code") or ""),
                                          "error": status})
                if cfg["stop_on_failure"]:
                    self._skip_rest(index + 1, "the queue stopped after a failure")
                    break
        with self._lock:
            items = self._state.get("items", [])
            finished_at = datetime.now().astimezone().isoformat()
            self._state["last"] = {
                "total": len(items),
                "done": sum(1 for item in items if item.get("status") == "done"),
                "failed": sum(1 for item in items
                              if item.get("status") in ("failed", "timeout")),
                "finished_at": finished_at,
            }
            # The record of this queue is gone when it ends: the runs it made
            # are in the run list, the queue itself leaves nothing behind.
            self._state["items"] = []
            self._state["current"] = None
            self._state["status"] = "idle"
            self._state["finished_at"] = finished_at
            self._save_state()

    # ---------- helpers ----------
    def _failed(self, index: int) -> bool:
        with self._lock:
            items = self._state.get("items", [])
            if 0 <= index < len(items):
                return str(items[index].get("status")) == "failed"
        return False

    def _skip_rest(self, start: int, reason: str) -> None:
        with self._lock:
            items = self._state.get("items", [])
            for index in range(start, len(items)):
                items[index].update({"status": "skipped", "error": reason})

    def _stop_requested(self) -> bool:
        with self._lock:
            return bool(self._stop)

    def _wait_for_other_runs(self, timeout: float) -> None:
        """Wait until no other run is going.

        Two runs at once fight over the account; the queue keeps to one even
        when the run belongs to another process.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._stop_requested() or not self._other_active_runs():
                return
            time.sleep(1.0)

    def _other_active_runs(self) -> list[dict[str, Any]]:
        store = self.service.store()
        rows = store.list_runs(limit=200)
        return [row for row in rows
                if str(row.get("status") or "") in ACTIVE_STATUSES]

    def _update(self, index: int, values: dict[str, Any]) -> None:
        with self._lock:
            items = self._state.get("items", [])
            if 0 <= index < len(items):
                items[index].update(values)
            self._state["current"] = {"index": index, **values}
            self._save_state()

    def _finish_item(self, index: int, values: dict[str, Any]) -> None:
        with self._lock:
            items = self._state.get("items", [])
            if 0 <= index < len(items):
                items[index].update(values)
            self._save_state()
