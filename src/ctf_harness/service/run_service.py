"""RunService: the single entry point CLI and Web share for runs (design doc §11.4).

Real runs go to the formal repository and are produced only by a real Gateway.
Mock runs are test executions: TestRepository, never visible in `/runs`.
"""
from __future__ import annotations

import json
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..adapters.local_dir import LocalChallengeAdapter
from ..config import Settings
from ..core.orchestrator import Orchestrator
from ..llm.gateway import Gateway
from ..models.events import EventType
from ..storage.repository import (TERMINAL_STATUSES, RunLockedError, RunNotFoundError,
                                  RunStore)

ACTIVE_STATUSES = ("CREATED", "PREPARING", "RECON", "SOLVING", "VERIFYING", "QUEUED")


class ServiceError(Exception):
    code = "error"
    status_code = 500

    def __init__(self, message: str, code: str | None = None, status_code: int | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code


class NotFound(ServiceError):
    code, status_code = "not_found", 404


class Conflict(ServiceError):
    code, status_code = "conflict", 409


class InvalidArgument(ServiceError):
    code, status_code = "invalid_argument", 422


class Unavailable(ServiceError):
    code, status_code = "unavailable", 503


def new_run_id() -> str:
    return f"R-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"


@dataclass
class ActiveRun:
    run_id: str
    orchestrator: Orchestrator | None = None
    inbox: queue.Queue = field(default_factory=queue.Queue)
    thread: threading.Thread | None = None
    done: threading.Event = field(default_factory=threading.Event)
    # Set when a cancel arrives before the loop exists; the loop starts cancelled.
    cancel_flag: threading.Event = field(default_factory=threading.Event)
    request_id: str | None = None
    error: str | None = None


class RunService:
    def __init__(self, settings: Settings | None = None, recover: bool = True):
        self.settings = settings or Settings.load()
        self._stores: dict[str, RunStore] = {}
        self._active: dict[str, ActiveRun] = {}
        self._pending: set[str] = set()
        self._lock = threading.Lock()
        if recover:
            self.recover_stale_runs()

    # ---------- repositories ----------
    def store(self, origin: str = "real_model") -> RunStore:
        if origin not in self._stores:
            self._stores[origin] = self.settings.open_store(test=(origin == "test"))
        return self._stores[origin]

    def close(self, timeout: float = 30.0) -> None:
        # sqlite3 segfaults if a connection is closed under a thread still using it.
        with self._lock:
            actives = list(self._active.values())
        for active in actives:
            if active.thread is not None:
                active.done.wait(timeout)
        alive = [a for a in actives if a.thread is not None and a.thread.is_alive()]
        if alive:
            # A run outlived the caller's wait: ask it to stop and give it one
            # more window before touching the connections it is writing to.
            for active in alive:
                active.cancel_flag.set()
                if active.orchestrator is not None:
                    try:
                        active.orchestrator.request_cancel()
                    except Exception:  # noqa: BLE001 - shutdown must not raise
                        pass
            for active in alive:
                active.done.wait(timeout)
        if any(a.thread is not None and a.thread.is_alive() for a in actives):
            # Still running: closing the store now would crash that thread. The
            # connections stay open; the process is on its way out anyway.
            return
        with self._lock:
            for store in self._stores.values():
                store.close()
            self._stores.clear()

    def _store_for(self, run_id: str) -> tuple[RunStore, dict[str, Any]]:
        for origin in ("real_model", "test"):
            store = self.store(origin)
            try:
                return store, store.get_run(run_id)
            except RunNotFoundError:
                continue
        raise NotFound(f"run not found: {run_id}")

    def recover_stale_runs(self) -> int:
        """Runs left non-terminal by a dead process become INTERRUPTED; nothing is resumed."""
        recovered = 0
        for origin in ("real_model", "test"):
            store = self.store(origin)
            for status in ACTIVE_STATUSES:
                for run in store.list_runs(status=status, limit=10_000):
                    if store.mark_interrupted(run["run_id"]):
                        recovered += 1
        return recovered

    # ---------- tasks ----------
    def register_task(self, challenge_dir: Path, model: str | None = None) -> dict[str, Any]:
        loaded = LocalChallengeAdapter(validators_root=self.settings.validators_root).load(challenge_dir)
        task_id = self.store().register_task(
            challenge_id=loaded.spec.challenge_id, title=loaded.spec.title,
            challenge_digest=loaded.snapshot_sha256, profile_ref=loaded.spec.runtime.profile,
            source_kind="local_dir", source_ref=str(Path(challenge_dir).resolve()),
            network_profile=loaded.spec.runtime.network_profile)
        return {**self.store().get_task(task_id), "model_profile": model}

    def register_local_task(self, challenge_dir: Path, model: str | None = None) -> dict[str, Any]:
        """Register a local challenge directory as a task."""
        return self.register_task(challenge_dir, model=model)

    def register_catalog_task(self, catalog_path: Path, challenge_id: str,
                              model: str | None = None) -> dict[str, Any]:
        """Register one task of a catalog.

        The registration freezes the public description of the selected task; the
        original catalog file is only used to locate it again.
        """
        from ..adapters.task_catalog import TaskCatalogAdapter
        adapter = TaskCatalogAdapter(self.settings.project_root)
        catalog = adapter.load(catalog_path)
        task = adapter.find(catalog, challenge_id)
        loaded = adapter.to_loaded_challenge(catalog, task)
        source_ref = f"{Path(catalog_path).resolve()}::{challenge_id}"
        # The registration freezes the public snapshot: the run follows the
        # registered task, the file is only the source location.
        snapshot = json.dumps({
            "mode": catalog.mode,
            "challenge_id": loaded.spec.challenge_id,
            "spec": loaded.spec.model_dump(mode="json"),
            "description_text": loaded.description_text,
            "snapshot_sha256": loaded.snapshot_sha256,
            # The credential the task hands to the agent.  It is already in the
            # description text; keeping it structured lets a judge ask the
            # target a question of its own after the task was registered.
            "access": dict(loaded.access or {}),
        }, ensure_ascii=False)
        task_id = self.store().register_task(
            challenge_id=loaded.spec.challenge_id, title=loaded.spec.title,
            challenge_digest=loaded.snapshot_sha256, profile_ref=loaded.spec.runtime.profile,
            source_kind="catalog", source_ref=source_ref,
            network_profile=loaded.spec.runtime.network_profile,
            dataset_version=f"catalog-v{catalog.version}-{loaded.snapshot_sha256[:12]}",
            public_snapshot=snapshot)
        return {**self.store().get_task(task_id), "model_profile": model}

    def load_registered_task(self, task_id: str) -> Any:
        """Load a registered task through the source kind it was registered with."""
        return self._load_task_row(self.store().get_task(task_id))

    def _load_task_row(self, row: dict[str, Any]) -> Any:
        source_kind = str(row.get("source_kind") or "")
        source_ref = str(row.get("source_ref") or "")
        if source_kind == "catalog":
            return self._load_catalog_task(row, source_ref)
        loaded = LocalChallengeAdapter(
            validators_root=self.settings.validators_root).load(Path(source_ref))
        registered = str(row.get("challenge_digest") or "")
        if registered and loaded.snapshot_sha256 != registered:
            raise Conflict(
                f"task {loaded.spec.challenge_id} changed on disk since it was registered "
                f"({registered[:12]} != {loaded.snapshot_sha256[:12]}); register a new version",
                "task_version_changed")
        return loaded

    def _load_catalog_task(self, row: dict[str, Any], source_ref: str) -> Any:
        """The registered task is authoritative; a changed source file is a conflict."""
        from ..adapters.local_dir import LoadedChallenge
        from ..adapters.task_catalog import TaskCatalogAdapter
        from ..models.challenge import ChallengeSpec

        snapshot = str(row.get("public_snapshot") or "")
        if snapshot:
            data = json.loads(snapshot)
            return LoadedChallenge(
                spec=ChallengeSpec(**data["spec"]),
                root=Path(source_ref.partition("::")[0]).parent,
                description_text=str(data.get("description_text", "")),
                attachments={},
                snapshot_sha256=str(data.get("snapshot_sha256", "")),
                access={str(k): str(v) for k, v in (data.get("access") or {}).items()},
            )
        # An older registration without a snapshot: read the file and check it.
        catalog_path, _, challenge_id = source_ref.partition("::")
        adapter = TaskCatalogAdapter(self.settings.project_root)
        catalog = adapter.load(Path(catalog_path))
        task = adapter.find(catalog, challenge_id)
        loaded = adapter.to_loaded_challenge(catalog, task)
        registered = str(row.get("challenge_digest") or "")
        if registered and loaded.snapshot_sha256 != registered:
            raise Conflict(
                f"task {loaded.spec.challenge_id} changed on disk since it was registered "
                f"({registered[:12]} != {loaded.snapshot_sha256[:12]}); register a new version",
                "task_version_changed")
        return loaded

    def list_tasks(self, challenge_id: str | None = None,
                   workspace_id: str | None = None,
                   source_kind: str | None = None) -> list[dict[str, Any]]:
        return self.store().list_tasks(challenge_id, workspace_id, source_kind)

    def _task_in(self, store: RunStore, task_id: str | None) -> dict[str, Any]:
        """Resolve a task, mirroring a formal task into the test store when needed."""
        if not task_id:
            raise InvalidArgument("task_id is required")
        try:
            return store.get_task(task_id)
        except RunNotFoundError:
            pass
        try:
            task = self.store().get_task(task_id)
        except RunNotFoundError:
            raise NotFound(f"task not found: {task_id}") from None
        mirrored = store.register_task(
            challenge_id=task["challenge_id"], title=task["title"],
            challenge_digest=task["challenge_digest"], profile_ref=task["profile_ref"],
            source_kind=task["source_kind"], source_ref=task["source_ref"],
            network_profile=task["network_profile"], dataset_version=task["dataset_version"],
            # A catalog task is authoritative through its stored snapshot; without
            # it the mirrored row falls back to reading the live catalog file.
            public_snapshot=str(task.get("public_snapshot") or ""))
        return store.get_task(mirrored)

    # ---------- create ----------
    def create_run(
        self, task_id: str, model_profile: str | None = None, budget_profile: str | None = None,
        thinking_override: bool | None = None, request_id: str | None = None,
        parent_run_id: str | None = None, mock: bool = False, mock_script: Path | None = None,
        allow_targets: list[str] | None = None,
        max_steps: int | None = None, network_profile: str | None = None,
        start: bool = True,
    ) -> tuple[dict[str, Any], bool]:
        """Idempotent on request_id. Returns (snapshot, created)."""
        # An unknown profile name is a caller mistake, not a run that starts and
        # then fails: reject it before anything is written.
        known_models = self.settings.models.get("models", {}) or {}
        if model_profile is not None and model_profile not in known_models:
            raise InvalidArgument(f"unknown model profile: {model_profile!r} "
                                  f"(known: {sorted(known_models)})")
        known_budgets = self.settings.policy.get("budget_profiles", {}) or {}
        if budget_profile is not None and known_budgets and budget_profile not in known_budgets:
            raise InvalidArgument(f"unknown budget profile: {budget_profile!r} "
                                  f"(known: {sorted(known_budgets)})")
        store = self.store("test" if mock else "real_model")
        task = self._task_in(store, task_id)
        if request_id:
            with self._lock:
                if request_id in self._pending:
                    raise Conflict("a run for this request_id is being created", "request_in_progress")
                self._pending.add(request_id)
        try:
            effective = self.settings.build_effective_config(model=model_profile, thinking=thinking_override)
            if mock:
                effective = effective.with_overrides(model_id="mock", backend="mock", credentials="not_required")
            elif effective.credentials == "missing":
                raise Unavailable("model credentials are not configured (LLM_API_KEY / LLM_BASE_URL)",
                                  "model_not_configured")
            existing = store.db.conn.execute(
                "SELECT run_id FROM runs WHERE request_id=?", (request_id,)).fetchone() if request_id else None
            if existing:
                return self.snapshot(str(existing[0])), False
            scheduled = next((a for a in self._active.values() if request_id and a.request_id == request_id), None)
            if scheduled is not None:  # already created, its first row not committed yet
                return self._provisional(scheduled.run_id, task, effective, mock), False
            run_id = new_run_id()
            active = ActiveRun(run_id=run_id, request_id=request_id)
            self._active[run_id] = active
            if start:
                args = (run_id, task, effective, model_profile, budget_profile, mock, mock_script,
                        parent_run_id, request_id, list(allow_targets or []),
                        max_steps, network_profile)
                active.thread = threading.Thread(target=self._execute, args=args, name=f"run-{run_id}", daemon=True)
                active.thread.start()
            return self._provisional(run_id, task, effective, mock), True
        finally:
            if request_id:
                self._pending.discard(request_id)

    def _provisional(self, run_id: str, task: dict[str, Any], effective: Any, mock: bool) -> dict[str, Any]:
        """What the caller sees before the loop has committed its first row."""
        return {"run_id": run_id, "task_id": task["task_id"], "challenge_id": task["challenge_id"],
                "status": "QUEUED", "verification_status": "NOT_CHECKED", "reason": None, "stop_code": None,
                "model_id": effective.model_id, "usage": {}, "todo_count": 0, "revision": 0, "last_seq": 0,
                "created_at": None, "ended_at": None, "execution_origin": "test" if mock else "real_model",
                "source": "native", "interaction": "autonomous", "active": True, "queued": True}

    def _execute(self, run_id, task, effective, model_profile, budget_profile, mock, mock_script,
                 parent_run_id, request_id, allow_targets,
                 max_steps: int | None = None, network_profile: str | None = None) -> None:
        active = self._active.get(run_id)
        store = self.store("test" if mock else "real_model")
        error = ""
        reflect_cfg: dict[str, Any] = {}
        try:
            loaded = self._load_task_row(task)
            if mock and mock_script is None:
                mock_script = self.settings.mock_script_path()
            # The configuration is resolved once and used by the Gateway and the
            # orchestrator alike; no layer reads the YAML or the environment again.
            # The backend fields (which environment variable holds the endpoint)
            # stay from the model config; the resolved values win over them.
            model_cfg = dict(self.settings.model_config(model_profile))
            model_cfg.update({key: value for key, value in effective.to_dict().items()
                              if key in ("model_id", "max_output_tokens", "thinking", "sampling",
                                         "request_timeout", "retries", "model_revision",
                                         "tokenizer_revision", "quantization")})
            reflect_cfg = dict(model_cfg)
            gateway = Gateway.build(model_cfg, mock=mock, mock_script=mock_script,
                                    settings=self.settings)
            from ..retrieval.router import RetrievalRouter
            from ..skills.router import SkillRouter

            skill_router = SkillRouter(self.settings.project_root / "skill_registry")
            orchestrator = Orchestrator(
                settings=self.settings, retrieval_router=RetrievalRouter(self.settings),
                skill_router=skill_router)
            if active is not None:
                active.orchestrator = orchestrator
            orchestrator.solve(
                loaded, gateway, mock=mock, budget_profile=budget_profile, max_steps=max_steps,
                effective=effective,
                store=store, task_id=task["task_id"], request_id=request_id,
                inbox=active.inbox if active else None, run_id=run_id,
                cancel_event=active.cancel_flag if active else None, parent_run_id=parent_run_id,
                allow_targets=allow_targets,
                network_profile=network_profile)
        except Exception as exc:  # noqa: BLE001 - a failed start is recorded, never hidden
            error = f"{type(exc).__name__}: {exc}"
            if active is not None:
                active.error = error
            self._record_failed_start(store, run_id, task, effective, error)
        finally:
            if not mock:
                # The terminal state is already committed by the orchestrator
                # (or by _record_failed_start).  Reflection runs on its own
                # connection in the background and cannot alter this run.
                try:
                    from ..evolution.auto_reflect import schedule_auto_reflection
                    schedule_auto_reflection(self.settings, run_id,
                                             model_cfg=reflect_cfg or None)
                except Exception:  # noqa: BLE001 - the hook is strictly best effort
                    pass
            if active is not None:
                active.done.set()

    def _record_failed_start(self, store: RunStore, run_id: str, task: dict[str, Any],
                             effective: Any, error: str) -> None:
        """The loop never started (backend unreachable, bad challenge): FAILED, visible, with its reason."""
        try:
            store.begin_run(run_id, task["task_id"], {"effective_config": effective.to_dict()},
                             task["challenge_id"], effective.model_id, store.origin)
        except RunNotFoundError:
            return
        except RunLockedError:
            # Another writer owns this run. Writing here would mark a run that is
            # still being solved as FAILED, so this process records nothing.
            return
        except Exception:
            pass  # the row exists: the loop itself records the failure
        try:
            store.append_event(run_id, EventType.run_failed, {"error": error[:500], "stage": "start"})
            store.save_snapshot(run_id, status="FAILED", reason=error, stop_code="runtime_error")
        except (RunLockedError, RunNotFoundError):
            # A foreign writer took the run between begin_run and here, or the
            # row is gone. Recording the failure would corrupt a run that is
            # still being solved, so this process records nothing - and the
            # exception must not escape into the run thread either.
            return
        finally:
            store.release_writer(run_id)

    # ---------- control ----------
    def cancel(self, run_id: str) -> dict[str, Any]:
        """Cooperative cancel. Repeated requests never produce a second terminal state."""
        store, run = self._store_for(run_id)
        if run["status"] in TERMINAL_STATUSES:
            raise Conflict("run already reached a terminal state", "run_not_active")
        active = self._active.get(run_id)
        live = bool(active and active.thread and active.thread.is_alive())
        if not live:
            # No live writer (e.g. a run left behind by another process): commit once.
            store.append_event(run_id, EventType.run_cancelled,
                               {"status": "CANCELLED", "stop_code": "user_cancelled",
                                "verification": run["verification_status"]})
            store.save_snapshot(run_id, status="CANCELLED", reason="user_cancelled", stop_code="user_cancelled")
            return {**self.snapshot(run_id), "cancel": "CANCELLED"}
        if active.orchestrator is not None:
            active.orchestrator.request_cancel()
        active.cancel_flag.set()
        return {**self.snapshot(run_id), "cancel": "CANCEL_REQUESTED"}

    def submit_message(self, run_id: str, text: str) -> dict[str, Any]:
        """Queue a user supplement; it joins at the next model request and marks the run assisted."""
        if not str(text or "").strip():
            raise InvalidArgument("message text is empty")
        store, run = self._store_for(run_id)
        if run["status"] in TERMINAL_STATUSES or not self.is_active(run_id):
            raise Conflict("run is not executing", "run_not_active")
        # The run can finish between the check above and the access below, so
        # take the entry once and treat a missing one as "no longer executing"
        # instead of a KeyError.
        active = self._active.get(run_id)
        if active is None or not (active.thread and active.thread.is_alive()):
            raise Conflict("run is not executing", "run_not_active")
        active.inbox.put(str(text))
        store.save_snapshot(run_id, interaction="assisted")
        return {"queued": True, "interaction": "assisted"}

    def rerun(self, run_id: str, **overrides: Any) -> tuple[dict[str, Any], bool]:
        _, run = self._store_for(run_id)
        if not run["task_id"]:
            raise Conflict("run has no registered task", "run_not_rerunnable")
        mock = run["execution_origin"] == "test"
        kwargs = {"parent_run_id": run_id, "mock": mock, **overrides}
        if mock and "mock_script" not in overrides:
            kwargs["mock_script"] = self.settings.mock_script_path()
        return self.create_run(run["task_id"], **kwargs)

    def wait(self, run_id: str, timeout: float | None = 30.0) -> dict[str, Any]:
        active = self._active.get(run_id)
        if active is not None:
            active.done.wait(timeout)
        return self.snapshot(run_id)

    def is_active(self, run_id: str) -> bool:
        active = self._active.get(run_id)
        return bool(active and active.thread and active.thread.is_alive())

    # ---------- reads ----------
    def list_runs(self, status: str | None = None, challenge_id: str | None = None,
                  task_id: str | None = None, source: str | None = None,
                  limit: int | None = None, offset: int = 0, test: bool = False) -> dict[str, Any]:
        store = self.store("test" if test else "real_model")
        size = self.settings.page_size(limit)
        filters = {"status": status, "challenge_id": challenge_id, "task_id": task_id, "source": source}
        return {"items": store.list_runs(limit=size, offset=offset, **filters),
                "total": store.count_runs(**filters), "limit": size, "offset": offset}

    def snapshot(self, run_id: str) -> dict[str, Any]:
        store, _ = self._store_for(run_id)
        try:
            snap = store.snapshot(run_id)
        except RunNotFoundError:
            raise NotFound(f"run not found: {run_id}") from None
        snap["usage"] = store.usage_summary(run_id)
        snap["active"] = self.is_active(run_id)
        try:
            snap["candidates"] = store.candidates(run_id)
        except Exception:  # noqa: BLE001 - candidates are optional in older records
            snap["candidates"] = []
        # The judge version is the one that produced the recorded verdicts; a run
        # without any validation has no judge version, not an unknown one.
        versions = [str(row.get("validator_version") or "") for row in store.validations(run_id)]
        snap["judge_version"] = versions[-1] if versions else None
        snap["task_title"] = self._task_title(store, snap.get("task_id"))
        return snap

    @staticmethod
    def _task_title(store: Any, task_id: str | None) -> str:
        """The name of the task a run belongs to.

        The reader knows the task by its name; the id is only useful to find
        the task again.  A run whose task is gone keeps an empty name.
        """
        if not task_id:
            return ""
        try:
            return str(store.get_task(str(task_id)).get("title") or "")
        except Exception:  # noqa: BLE001 - a missing task is not a broken run
            return ""

    def events(self, run_id: str, after_seq: int = 0, limit: int | None = None,
               min_level: str | None = None, types: list[str] | None = None) -> dict[str, Any]:
        store, _ = self._store_for(run_id)
        size = self.settings.page_size(limit)
        return {"items": store.events(run_id, after_seq, size, min_level, types),
                "last_seq": store.last_seq(run_id), "limit": size, "after_seq": after_seq}

    def wait_for_events(self, run_id: str, after_seq: int, timeout: float = 25.0,
                        min_level: str | None = None) -> dict[str, Any]:
        """Polling feed behind SSE: new events, or an empty page when nothing arrived in time."""
        interval = float(self.settings.console_setting("sse", "poll_interval_s", 0.5))
        deadline = time.monotonic() + timeout
        while True:
            store, _ = self._store_for(run_id)
            page = store.events(run_id, after_seq, self.settings.page_size(None), min_level)
            if page or time.monotonic() >= deadline:
                return {"items": page, "last_seq": store.last_seq(run_id), "after_seq": after_seq}
            time.sleep(interval)

    def run_detail(self, run_id: str, section: str) -> Any:
        store, _ = self._store_for(run_id)
        readers = {
            "manifest": store.get_manifest, "messages": store.messages, "notes": store.notes,
            "todos": store.todos, "artifacts": store.artifacts, "validations": store.validations,
            "model_calls": store.model_calls, "tool_calls": store.tool_calls,
        }
        if section not in readers:
            raise NotFound(f"unknown section: {section}")
        return readers[section](run_id)

    def diagnose(self, run_id: str) -> dict[str, Any]:
        """Incomplete calls and chain state of a run (T17)."""
        store, run = self._store_for(run_id)
        return {"run_id": run_id, "status": run["status"], "reason": run["reason"],
                "incomplete_tool_calls": store.incomplete_tool_calls(run_id),
                "chain_valid": store.chain_valid(run_id),
                "last_seq": run["last_seq"], "stored_last_seq": store.last_seq(run_id)}

    def report_path(self, run_id: str) -> Path:
        store, _ = self._store_for(run_id)
        root = self.settings.test_root if store.origin == "test" else self.settings.runs_root
        return root / run_id / "report.md"

    def artifact_content(self, run_id: str, artifact_id: str,
                         max_bytes: int = 256 * 1024) -> dict[str, Any]:
        """The bytes of one artifact, read from the run's own artifact store.

        The content is capped and the real size is reported, so a truncated
        preview never pretends to be the whole artifact.
        """
        store, _ = self._store_for(run_id)
        rows = [row for row in store.artifacts(run_id)
                if row.get("artifact_id") == artifact_id]
        if not rows:
            raise NotFound(f"artifact not found: {artifact_id}")
        row = rows[0]
        root = self.settings.test_root if store.origin == "test" else self.settings.runs_root
        digest = str(row.get("digest") or "")
        if not digest:
            digest = str(row.get("uri", "")).rsplit("/", 1)[-1]
        if not digest or "/" in digest or digest in (".", ".."):
            raise NotFound(f"artifact not found: {artifact_id}")
        path = root / run_id / "artifacts" / "sha256" / digest
        if not path.is_file():
            raise NotFound(f"artifact content is not available on disk: {artifact_id}")
        data = path.read_bytes()
        total = len(data)
        clipped = data[:max_bytes]
        try:
            text = clipped.decode("utf-8")
            binary = False
        except UnicodeDecodeError:
            text = clipped.decode("utf-8", errors="replace")
            binary = True
        return {
            "artifact_id": artifact_id,
            "kind": str(row.get("kind", "")),
            "size_bytes": total,
            "returned_bytes": len(clipped),
            "truncated": total > len(clipped),
            "binary": binary,
            "content": text,
        }
