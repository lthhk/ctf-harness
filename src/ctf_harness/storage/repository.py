"""Run repository over SQLite (design doc §9.1, §9.2).

One run has one writer at a time. Every event the harness emits is ingested in a
single transaction that also updates the rows derived from it (model calls, tool
calls, validations) and the run's `last_seq`; the turn snapshot is a separate
commit. Both can be rebuilt from the event stream.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import threading
from typing import Any

from ..models.events import Event, EventType, event_digest, event_level
from .database import Database, utcnow

# Live writers, keyed by (resolved database path, run_id). Single process only.
# The value is the token of the store object that took the writer, so a store
# only ever releases its own registrations.
_WRITERS: dict[tuple[str, str], int] = {}
_WRITERS_LOCK = threading.Lock()
_OWNER_TOKENS = itertools.count(1)

# The boot id of the running kernel. It changes on every reboot.
_BOOT_ID: str | None = None
_BOOT_ID_KNOWN = False

TERMINAL_STATUSES = ("SUCCEEDED", "EXHAUSTED", "STOPPED",
                     "FAILED", "CANCELLED", "INTERRUPTED")


def _boot_id() -> str | None:
    """The boot id of the running kernel. It changes on every reboot."""
    global _BOOT_ID, _BOOT_ID_KNOWN
    if not _BOOT_ID_KNOWN:
        _BOOT_ID_KNOWN = True
        try:
            with open("/proc/sys/kernel/random/boot_id", "r", encoding="ascii") as fh:
                _BOOT_ID = fh.read().strip() or None
        except OSError:
            _BOOT_ID = None
    return _BOOT_ID


def _procfs_available() -> bool:
    """Whether /proc is there (Linux)."""
    return os.path.isdir("/proc/self")


def _proc_start_ticks(pid: int) -> int | None:
    """The start time of a process in ticks since boot. Linux only."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    end = raw.rfind(b")")  # the command name may contain spaces and parentheses
    if end < 0:
        return None
    fields = raw[end + 1:].split()
    # /proc/<pid>/stat: the command name is field 2, the start time is field 22.
    if len(fields) < 20:
        return None
    try:
        return int(fields[19])
    except ValueError:
        return None


def _process_identity() -> tuple[str | None, int | None]:
    """The identity of this process: its boot id and its start time since boot."""
    boot_id = _boot_id()
    ticks = _proc_start_ticks(os.getpid()) if _procfs_available() else None
    return boot_id, ticks


def _pid_alive(pid: int) -> bool | None:
    """Whether the process is alive. `None` means the question cannot be answered.

    `kill(pid, 0)` only probes on POSIX: on Windows the same call would end the
    process instead of asking about it.
    """
    if pid <= 0 or os.name != "posix":
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # it is there, it is just not ours to signal
    except OSError:
        return None
    return True


def _as_ticks(value: Any) -> int | None:
    """A recorded start time as a number, or None when it cannot be read.

    A row that holds something else than a number cannot be compared with the
    start time of a process: it is not a proof that the pid was reused.
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _writer_is_gone(run: dict[str, Any]) -> bool:
    """Whether the writer recorded on the run is certainly gone.

    `False` keeps the run as it is: a writer that is alive, or a question that
    cannot be answered, is never interrupted.
    """
    pid = run.get("writer_pid")
    if pid is None:
        return True  # no writer was ever recorded
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return True
    if pid <= 0:
        return True
    if pid == os.getpid():
        # Our own process: the in-process registry already said that no writer
        # runs here, so this registration is stale.
        return True
    boot_id = run.get("writer_boot_id")
    start_ticks = run.get("writer_start_ticks")
    current_boot = _boot_id()
    if boot_id and current_boot and boot_id != current_boot:
        return True  # the machine rebooted: the writer cannot be alive
    if start_ticks is not None and _procfs_available():
        ticks = _proc_start_ticks(pid)
        recorded = _as_ticks(start_ticks)
        if ticks is not None and recorded is not None:
            # A reused pid belongs to another process: the writer is gone.
            # Only a start time that is clearly a different one says so.
            return ticks != recorded
        # The start time cannot be read or compared: the pid has the last word.
    alive = _pid_alive(pid)  # an older row: the pid is all we know
    if alive is None:
        return False  # unknown: keep the run
    return not alive


class RunNotFoundError(LookupError):
    pass


class TaskInUseError(RuntimeError):
    """A task that runs still point at cannot be deleted as it is."""


class RunLockedError(RuntimeError):
    """Another writer owns this run."""


RunLocked = RunLockedError


class RunStore:
    """SQLite-backed repository. `origin` decides which execution records it accepts."""

    origin = "real_model"
    kind = "formal"

    def __init__(self, db: Database):
        self.db = db
        self._last_seq: dict[str, int] = {}
        self._owner_token = next(_OWNER_TOKENS)

    # ---------- workspace / tasks ----------
    def ensure_workspace(self, workspace_id: str = "default", name: str = "Default") -> str:
        with self.db.transaction() as conn:
            conn.execute("INSERT OR IGNORE INTO workspaces VALUES (?, ?, ?)", (workspace_id, name, utcnow()))
        return workspace_id

    def workspaces(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.conn.execute("SELECT * FROM workspaces ORDER BY created_at")]

    def register_task(self, challenge_id: str, title: str, challenge_digest: str,
                      profile_ref: str, source_kind: str, source_ref: str,
                      network_profile: str, workspace_id: str = "default",
                      dataset_version: str = "unversioned",
                      public_snapshot: str = "") -> str:
        """Idempotent: the same challenge content resolves to the same task.

        The public snapshot freezes what the task is; the execution follows the
        registration, not whatever the source file says today.
        """
        self.ensure_workspace(workspace_id)
        row = self.db.conn.execute(
            "SELECT task_id FROM tasks WHERE workspace_id=? AND challenge_id=? AND challenge_digest=? "
            "AND dataset_version=?",
            (workspace_id, challenge_id, challenge_digest, dataset_version)).fetchone()
        if row:
            return str(row[0])
        task_id = f"T-{os.urandom(6).hex()}"
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO tasks (task_id, workspace_id, challenge_id, title, dataset_version, "
                "challenge_digest, profile_ref, source_kind, source_ref, network_profile, created_at, "
                "public_snapshot) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (task_id, workspace_id, challenge_id, title, dataset_version, challenge_digest,
                 profile_ref, source_kind, source_ref, network_profile, utcnow(), public_snapshot))
        return task_id

    def get_task(self, task_id: str) -> dict[str, Any]:
        row = self.db.conn.execute("SELECT * FROM tasks WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise RunNotFoundError(f"task not found: {task_id}")
        return dict(row)

    def delete_task(self, task_id: str, detach_runs: bool = False) -> int:
        """Remove a task from the registry.

        The runs that used it keep their own record.  `detach_runs` decides
        what happens to the link: without it the delete is refused while runs
        still point at the task, with it the runs lose the link and the task
        goes away.  Returns how many runs referenced the task.
        """
        row = self.db.conn.execute("SELECT task_id FROM tasks WHERE task_id=?",
                                   (task_id,)).fetchone()
        if row is None:
            raise RunNotFoundError(f"task not found: {task_id}")
        with self.db.transaction() as conn:
            referenced = int(conn.execute("SELECT COUNT(*) FROM runs WHERE task_id=?",
                                          (task_id,)).fetchone()[0])
            if referenced and not detach_runs:
                raise TaskInUseError(
                    f"{referenced} run(s) still use this task; delete them first "
                    "or delete the task with force")
            if referenced:
                conn.execute("UPDATE runs SET task_id=NULL WHERE task_id=?", (task_id,))
            conn.execute("DELETE FROM tasks WHERE task_id=?", (task_id,))
        return referenced

    def list_tasks(self, challenge_id: str | None = None,
                   workspace_id: str | None = None,
                   source_kind: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM tasks", []
        clauses = []
        if challenge_id:
            clauses.append("challenge_id=?")
            args.append(challenge_id)
        if workspace_id:
            clauses.append("workspace_id=?")
            args.append(workspace_id)
        if source_kind:
            clauses.append("source_kind=?")
            args.append(source_kind)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        return [dict(r) for r in self.db.conn.execute(sql + " ORDER BY created_at", args)]

    # ---------- run lifecycle ----------
    def begin_run(self, run_id: str, task_id: str | None, manifest: dict[str, Any],
                  challenge_id: str, model_id: str, execution_origin: str,
                  parent_run_id: str | None = None, request_id: str | None = None) -> None:
        if execution_origin != self.origin:
            raise ValueError(f"{self.kind} repository rejects execution_origin={execution_origin!r}")
        key = (str(self.db.path.resolve()), run_id)
        with _WRITERS_LOCK:
            if key in _WRITERS:
                raise RunLockedError(f"run {run_id} already has an active writer")
            _WRITERS[key] = self._owner_token
        boot_id, start_ticks = _process_identity()
        try:
            with self.db.transaction() as conn:
                conn.execute(
                    "INSERT INTO runs (run_id, task_id, workspace_id, parent_run_id, request_id, challenge_id, "
                    "model_id, execution_origin, source, status, writer_pid, writer_boot_id, "
                    "writer_start_ticks, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, task_id, "default", parent_run_id, request_id, challenge_id, model_id,
                     execution_origin, "native", "CREATED", os.getpid(), boot_id, start_ticks,
                     utcnow(), utcnow()))
                conn.execute(
                    "INSERT INTO run_manifests (run_id, manifest_json, config_digest, skill_versions) VALUES (?,?,?,?)",
                    (run_id, json.dumps(manifest, ensure_ascii=False, default=str),
                     manifest.get("effective_config", {}).get("digest", ""),
                     json.dumps(manifest.get("skill_versions", {}))))
        except Exception:
            self.release_writer(run_id)
            raise

    def update_manifest(self, run_id: str, manifest: dict[str, Any],
                        skill_versions: dict[str, Any] | None = None) -> None:
        """The manifest is finalised when the run ends (e.g. selected skill versions)."""
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE run_manifests SET manifest_json=?, config_digest=?, skill_versions=? WHERE run_id=?",
                (json.dumps(manifest, ensure_ascii=False, default=str),
                 manifest.get("effective_config", {}).get("digest", ""),
                 json.dumps(skill_versions or manifest.get("skill_versions", {})), run_id))

    def release_writer(self, run_id: str) -> None:
        """Release the writer of a run. Only this store's own writer is released."""
        key = (str(self.db.path.resolve()), run_id)
        with _WRITERS_LOCK:
            if _WRITERS.get(key) == self._owner_token:
                _WRITERS.pop(key, None)

    def has_writer(self, run_id: str) -> bool:
        return (str(self.db.path.resolve()), run_id) in _WRITERS

    def _assert_writable(self, run_id: str) -> None:
        """Refuse to write a run that another live writer owns.

        A process that failed to take the writer lock used to go on and append
        events and snapshots anyway, which turned a foreign run into FAILED
        while its own loop was still solving. A terminal run stays writable
        (re-validation and cancellation of a finished run are legitimate), and
        a run whose recorded writer is gone stays writable too.
        """
        key = (str(self.db.path.resolve()), run_id)
        with _WRITERS_LOCK:
            owner = _WRITERS.get(key)
        if owner == self._owner_token:
            return
        row = self.db.conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return  # the caller reports the missing run itself
        run = self._decode(dict(row))
        if run.get("status") in TERMINAL_STATUSES:
            return
        if owner is not None:
            raise RunLockedError(f"run {run_id} is being written by another store")
        if not _writer_is_gone(run):
            raise RunLockedError(f"run {run_id} still has a live writer")

    # ---------- event ingestion ----------
    def _max_seq(self, run_id: str) -> int:
        row = self.db.conn.execute("SELECT COALESCE(MAX(seq),0) FROM events WHERE run_id=?", (run_id,)).fetchone()
        return int(row[0])

    def ingest(self, event: Event) -> None:
        """Append one event and the rows derived from it in the same transaction."""
        cached = self._last_seq.get(event.run_id)
        last = cached if cached is not None else self._max_seq(event.run_id)
        if event.seq <= last:
            # The cached sequence number can be ahead of the database after a
            # rolled back write: only the database may call an event a replay.
            if event.seq <= self._max_seq(event.run_id):
                return  # a replayed event never writes its sequence number twice
        with self.db.transaction() as conn:
            self._write_event(conn, event)
        self._last_seq[event.run_id] = event.seq

    def _write_event(self, conn, event: Event) -> None:
        """Write one event and the rows derived from it. The caller owns the transaction."""
        data = event.data or {}
        now = utcnow()
        conn.execute(
            "INSERT INTO events (run_id, seq, event_id, schema_version, event_type, level, time, "
            "correlation_id, call_state, prev_hash, hash, hash_version, payload) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (event.run_id, event.seq, event.event_id, event.schema_version, event.event_type.value,
             event.level or event_level(event.event_type), event.timestamp.isoformat(),
             event.correlation_id, event.call_state, event.prev_hash, event.hash,
             "ctf-sha256-v1" if "hash_version" in event.model_fields_set else "legacy-sha256-v0",
             json.dumps(data, ensure_ascii=False, default=str)))
        self._derive(conn, event, data, now)
        conn.execute(
            "UPDATE runs SET last_seq=?, revision=revision+1, updated_at=? WHERE run_id=?",
            (event.seq, now, event.run_id))

    def _derive(self, conn, event: Event, data: dict[str, Any], now: str) -> None:
        run_id, etype = event.run_id, event.event_type
        if etype in (EventType.model_responded, EventType.model_error):
            conn.execute(
                "INSERT INTO model_calls (request_id, run_id, turn_id, attempt, purpose, actual_model, "
                "input_tokens, output_tokens, usage_source, finish_reason, latency_ms, error_code, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(request_id) DO UPDATE SET "
                "input_tokens=excluded.input_tokens, output_tokens=excluded.output_tokens, "
                "usage_source=excluded.usage_source, finish_reason=excluded.finish_reason, "
                "latency_ms=excluded.latency_ms, error_code=excluded.error_code",
                (str(data.get("request_id") or f"{run_id}:E{event.seq}"), run_id, str(data.get("turn_id", "")),
                 int(data.get("attempt", 1) or 1), str(data.get("purpose", "action")),
                 str(data.get("model", "")), data.get("input_tokens"), data.get("output_tokens"),
                 str(data.get("usage_source", "unknown")), data.get("finish_reason"),
                 data.get("latency_ms"), data.get("error_code"), now))
        elif etype == EventType.tool_started:
            conn.execute(
                "INSERT INTO tool_calls (tool_call_id, run_id, tool_name, status, started_at) "
                "VALUES (?,?,?,'RUNNING',?) ON CONFLICT(run_id, tool_call_id) DO UPDATE SET "
                "status='RUNNING', started_at=excluded.started_at, tool_name=excluded.tool_name",
                (str(data.get("tool_call_id", "")), run_id, str(data.get("tool", "")), now))
        elif etype in (EventType.tool_completed, EventType.tool_failed):
            conn.execute(
                "INSERT INTO tool_calls (tool_call_id, run_id, tool_name, status, exit_code, error_category, "
                "duration_ms, result_ref, summary, completed_at) VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(run_id, tool_call_id) DO UPDATE SET status=excluded.status, "
                "exit_code=excluded.exit_code, error_category=excluded.error_category, "
                "duration_ms=excluded.duration_ms, result_ref=excluded.result_ref, summary=excluded.summary, "
                "completed_at=excluded.completed_at",
                (str(data.get("tool_call_id", "")), run_id, str(data.get("tool", "")),
                 str(data.get("status", "failed" if etype == EventType.tool_failed else "ok")),
                 data.get("exit_code"), str(data.get("error_category", "") or ""), data.get("duration_ms"),
                 next(iter(data.get("artifact_refs") or []), ""), str(data.get("summary", ""))[:1000], now))
        elif etype == EventType.artifact_created:
            self._register_artifact(conn, run_id, str(data.get("uri", "")),
                                    str(data.get("digest", "")), str(data.get("kind", "")),
                                    int(data.get("size_bytes", 0) or 0), now)
        elif etype in (EventType.action_validated, EventType.action_invalid):
            self._register_artifact(conn, run_id, str(data.get("response_artifact_ref", "")),
                                    str(data.get("response_artifact_digest", "")),
                                    "model_response",
                                    int(data.get("response_artifact_size", 0) or 0), now)
        elif etype == EventType.todo_updated:
            conn.execute(
                "INSERT INTO todos VALUES (?,?,?,?,?,?) ON CONFLICT(run_id, entity_id) DO UPDATE SET "
                "revision=excluded.revision, text=excluded.text, status=excluded.status, updated_at=excluded.updated_at",
                (run_id, str(data["id"]), int(data.get("revision", 1)), str(data.get("text", "")),
                 str(data.get("status", "pending")), now))
            conn.execute(
                "UPDATE runs SET todo_count=(SELECT COUNT(*) FROM todos WHERE run_id=? AND status!='done') "
                "WHERE run_id=?", (run_id, run_id))
        elif etype == EventType.note_updated:
            conn.execute(
                "INSERT INTO notes VALUES (?,?,?,?,?,?) ON CONFLICT(run_id, entity_id) DO UPDATE SET "
                "revision=excluded.revision, text=excluded.text, refs=excluded.refs, updated_at=excluded.updated_at",
                (run_id, str(data["id"]), int(data.get("revision", 1)), str(data.get("text", "")),
                 json.dumps(data.get("refs") or []), now))
        elif etype in (EventType.user_message, EventType.assistant_message):
            conn.execute(
                "INSERT INTO messages (run_id, message_id, seq, role, content_preview, interaction, created_at) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(run_id, message_id) DO UPDATE SET "
                "content_preview=excluded.content_preview",
                (run_id, f"M-{event.seq:04d}", event.seq,
                 "user" if etype == EventType.user_message else "assistant",
                 str(data.get("preview", "")), str(data.get("interaction", "autonomous")), now))
        elif etype == EventType.validation_recorded:
            conn.execute(
                "INSERT INTO validations (run_id, validation_id, candidate_digest, kind, validator_version, "
                "validator_ref, verdict, trace, rejections, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(run_id, validation_id) DO UPDATE SET verdict=excluded.verdict, trace=excluded.trace, "
                "validator_ref=excluded.validator_ref, validator_version=excluded.validator_version",
                (run_id, str(data.get("validation_id", "")), str(data.get("candidate_hash", "")),
                 str(data.get("kind", "")), str(data.get("validator_version", "")),
                 str(data.get("validator_ref", "")), str(data.get("verdict", "")), data.get("trace"),
                 int(data.get("rejections", 0) or 0), now))

    @staticmethod
    def _register_artifact(conn: Any, run_id: str, uri: str, digest: str, kind: str,
                           size_bytes: int, now: str) -> None:
        """Record one artifact row so the console can list and read it."""
        if not uri:
            return
        digest = digest or uri.rsplit("/", 1)[-1]
        conn.execute(
            "INSERT INTO artifacts (artifact_id, run_id, uri, digest, kind, size_bytes, "
            "relative_key, created_at) VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(run_id, artifact_id) DO UPDATE SET size_bytes=excluded.size_bytes, "
            "kind=excluded.kind",
            (digest[:16] or uri, run_id, uri, digest, kind, int(size_bytes),
             f"artifacts/sha256/{digest}", now))

    def insert_legacy_run(self, conn, run: dict[str, Any], manifest: dict[str, Any]) -> None:
        """Replace one legacy record (rows only; events follow through `ingest`)."""
        for table in ("events", "model_calls", "tool_calls", "validations", "messages", "notes", "todos",
                      "artifacts", "run_manifests"):
            conn.execute(f"DELETE FROM {table} WHERE run_id=?", (run["run_id"],))
        conn.execute("DELETE FROM runs WHERE run_id=?", (run["run_id"],))
        columns = ", ".join(run)
        marks = ", ".join("?" * len(run))
        conn.execute(f"INSERT INTO runs ({columns}) VALUES ({marks})", tuple(run.values()))
        conn.execute(
            "INSERT INTO run_manifests (run_id, manifest_json, config_digest, skill_versions, harness_revision) "
            "VALUES (?,?,?,?,?)",
            (run["run_id"], json.dumps(manifest, ensure_ascii=False, default=str), "",
             json.dumps(manifest.get("skill_versions", {})), str(manifest.get("harness_commit", ""))))

    def save_snapshot(self, run_id: str, **fields: Any) -> dict[str, Any]:
        """Commit the turn checkpoint. `ended_at` is set by the first terminal snapshot."""
        self._assert_writable(run_id)
        allowed = ("status", "verification_status", "reason", "stop_code", "interaction",
                   "usage", "todo_count", "ended_at", "flag_status", "final_answer")
        updates = {k: v for k, v in fields.items() if k in allowed}
        if "usage" in updates:
            updates["usage"] = json.dumps(updates["usage"], ensure_ascii=False, default=str)
        if isinstance(updates.get("reason"), str):
            updates["reason"] = updates["reason"][:1000]
        if updates.get("status") in TERMINAL_STATUSES:
            updates.setdefault("ended_at", utcnow())
        updates["updated_at"] = utcnow()
        assignments = ", ".join(f"{k}=?" for k in updates)
        with self.db.transaction() as conn:
            cur = conn.execute(f"UPDATE runs SET {assignments} WHERE run_id=?", (*updates.values(), run_id))
            if cur.rowcount == 0:
                raise RunNotFoundError(f"run not found: {run_id}")
        return self.get_run(run_id)

    def register_candidate(self, run_id: str, candidate: dict[str, Any]) -> None:
        """Store one candidate record with its own provenance and verdicts."""
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO run_candidates(run_id, candidate_id, candidate_hash, candidate_value, "
                "origin, format_verdict, independent_verdict, "
                "first_seen_attempt_id, first_seen_artifact_ref, derivation_ref, notes, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(run_id, candidate_id) DO UPDATE SET "
                # The value and its hash change when a transcription correction
                # replaces what the model typed with what the target said. Without
                # these two the console kept showing the mistyped string while the
                # report showed the corrected one.
                "candidate_value=excluded.candidate_value, "
                "candidate_hash=excluded.candidate_hash, "
                "format_verdict=excluded.format_verdict, "
                "independent_verdict=excluded.independent_verdict, notes=excluded.notes",
                (run_id, candidate.get("candidate_id"), candidate.get("candidate_hash", ""),
                 candidate.get("candidate_value", ""), candidate.get("origin", "model_proposed"),
                 candidate.get("format_verdict", "invalid"),
                 candidate.get("independent_verdict", "unavailable"),
                 candidate.get("first_seen_attempt_id"), candidate.get("first_seen_artifact_ref"),
                 candidate.get("derivation_ref"), candidate.get("notes", ""), utcnow()))

    def candidates(self, run_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM run_candidates WHERE run_id=? ORDER BY candidate_id", (run_id,))]

    def append_event(self, run_id: str, event_type: EventType, data: dict[str, Any],
                     call_state: str | None = None, correlation_id: str | None = None) -> Event:
        """Append an event the running loop did not emit (recovery, user input, import)."""
        self._assert_writable(run_id)
        event = self._build_event(self.db.conn, run_id, event_type, data, call_state, correlation_id)
        self.ingest(event)
        return event

    def _build_event(self, conn, run_id: str, event_type: EventType, data: dict[str, Any],
                     call_state: str | None = None,
                     correlation_id: str | None = None) -> Event:
        """The next event of a run, built on the chain stored in the database."""
        last = conn.execute(
            "SELECT seq, hash FROM events WHERE run_id=? ORDER BY seq DESC LIMIT 1", (run_id,)).fetchone()
        seq = int(last[0]) + 1 if last else 1
        payload = {"event_id": f"EVT-{seq:04d}", "run_id": run_id, "seq": seq,
                   "event_type": event_type.value, "data": data, "call_state": call_state,
                   "prev_hash": last[1] if last else "0" * 64, "hash_version": "ctf-sha256-v1"}
        digest = event_digest(payload)
        return Event(**{**payload, "hash": digest, "correlation_id": correlation_id})

    def mark_interrupted(self, run_id: str, reason: str = "process_interrupted") -> bool:
        """A non-terminal run whose writer is gone is interrupted, never resumed.

        The decision is taken inside one write transaction: the run and its
        owner are read again there, so a recovery that arrives while another
        one commits finds the run terminal and writes nothing. A writer that is
        still alive, or a question that cannot be answered, keeps the run.
        """
        try:
            with self.db.transaction() as conn:
                row = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
                if row is None:
                    raise RunNotFoundError(f"run not found: {run_id}")
                run = self._decode(dict(row))
                if run["status"] in TERMINAL_STATUSES:
                    return False
                if self.has_writer(run_id):
                    return False  # this process still owns the run
                if not _writer_is_gone(run):
                    return False  # the writer is alive, or the answer is unknown
                event = self._build_event(conn, run_id, EventType.run_interrupted,
                                          {"status": "INTERRUPTED", "stop_code": reason,
                                           "last_status": run["status"],
                                           "source": "startup_recovery",
                                           "writer_pid": run.get("writer_pid")})
                self._write_event(conn, event)
                now = utcnow()
                conn.execute(
                    "UPDATE runs SET status='INTERRUPTED', reason=?, stop_code=?, "
                    "ended_at=COALESCE(ended_at, ?), updated_at=? WHERE run_id=?",
                    (str(reason)[:1000], reason, now, now, run_id))
                seq = event.seq
        except Exception:
            # The write was rolled back: forget the sequence number, so that the
            # retry writes the event instead of skipping it.
            self._last_seq.pop(run_id, None)
            raise
        self._last_seq[run_id] = seq
        return True

    # ---------- reads ----------
    def get_run(self, run_id: str) -> dict[str, Any]:
        row = self.db.conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFoundError(f"run not found: {run_id}")
        return self._decode(dict(row))

    def list_runs(self, status: str | None = None, challenge_id: str | None = None,
                  task_id: str | None = None, source: str | None = None,
                  limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        clauses, args = [], []
        for column, value in (("status", status), ("challenge_id", challenge_id),
                              ("task_id", task_id), ("source", source)):
            if value:
                clauses.append(f"{column}=?")
                args.append(value)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        rows = self.db.conn.execute(
            f"SELECT * FROM runs{where} ORDER BY created_at DESC, run_id DESC LIMIT ? OFFSET ?",
            (*args, limit, offset))
        return [self._decode(dict(r)) for r in rows]

    #: The only columns a caller may filter on. The column name goes into the
    #: statement, so an arbitrary keyword must never reach it.
    _COUNT_FILTERS = frozenset({"status", "challenge_id", "task_id", "source",
                               "execution_origin", "workspace_id", "evaluation_scope"})

    def count_runs(self, **filters: str | None) -> int:
        clauses, args = [], []
        for column, value in filters.items():
            if column not in self._COUNT_FILTERS:
                raise ValueError(f"unknown filter column: {column!r}")
            if value:
                clauses.append(f"{column}=?")
                args.append(value)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        return int(self.db.conn.execute(f"SELECT COUNT(*) FROM runs{where}", args).fetchone()[0])

    def get_manifest(self, run_id: str) -> dict[str, Any]:
        row = self.db.conn.execute("SELECT * FROM run_manifests WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise RunNotFoundError(f"run not found: {run_id}")
        return json.loads(row["manifest_json"])

    def snapshot(self, run_id: str) -> dict[str, Any]:
        run = self.get_run(run_id)
        keys = ("run_id", "task_id", "challenge_id", "status", "verification_status", "reason",
                "stop_code", "model_id", "usage", "todo_count", "revision", "last_seq",
                "created_at", "ended_at", "execution_origin", "source", "interaction", "parent_run_id",
                "flag_status", "final_answer", "ingest_method", "evaluation_scope")
        return {k: run[k] for k in keys}

    def events(self, run_id: str, after_seq: int = 0, limit: int = 200,
               min_level: str | None = None, types: list[str] | None = None) -> list[dict[str, Any]]:
        """Events with seq > after_seq, ordered. `min_level` keeps levels at or above it."""
        clauses, args = ["run_id=?", "seq>?"], [run_id, after_seq]
        if min_level:
            clauses.append("level<=?")
            args.append(min_level)
        if types:
            clauses.append("event_type IN (" + ",".join("?" * len(types)) + ")")
            args.extend(types)
        rows = self.db.conn.execute(
            f"SELECT * FROM events WHERE {' AND '.join(clauses)} ORDER BY seq LIMIT ?", (*args, limit))
        return [self._event_row(r) for r in rows]

    def last_seq(self, run_id: str) -> int:
        return self._max_seq(run_id)

    def messages(self, run_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM messages WHERE run_id=? ORDER BY seq, rowid", (run_id,))]

    def record_message(self, run_id: str, message_id: str, seq: int, role: str, preview: str,
                       content_ref: str = "", tool_call_id: str = "",
                       interaction: str = "autonomous") -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(run_id, message_id) DO UPDATE SET "
                "content_preview=excluded.content_preview, content_ref=excluded.content_ref",
                (run_id, message_id, seq, role, preview[:1000], content_ref, tool_call_id, interaction, utcnow()))

    def notes(self, run_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM notes WHERE run_id=? ORDER BY entity_id", (run_id,))]

    def todos(self, run_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM todos WHERE run_id=? ORDER BY entity_id", (run_id,))]

    # ---------- evaluation batches ----------
    def create_evaluation_batch(self, batch_id: str, dataset_version: str,
                                frozen_config_digest: str, status: str = "running",
                                member_run_ids: list[str] | None = None) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO evaluation_batches (batch_id, dataset_version, frozen_config_digest, "
                "status, member_run_ids, created_at) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(batch_id) DO UPDATE SET status=excluded.status, "
                "member_run_ids=excluded.member_run_ids",
                (batch_id, dataset_version, frozen_config_digest, status,
                 json.dumps(member_run_ids or []), utcnow()))
            # A member must be an existing run: the batch cannot claim one that does
            # not exist. The member rows are written separately, once the runs exist.
            for run_id in member_run_ids or []:
                conn.execute(
                    "INSERT INTO evaluation_members(batch_id, run_id) VALUES (?,?) "
                    "ON CONFLICT DO NOTHING", (batch_id, run_id))

    def update_evaluation_batch_members(self, batch_id: str, run_ids: list[str]) -> None:
        """Record the planned members of a batch without touching the member rows."""
        with self.db.transaction() as conn:
            conn.execute("UPDATE evaluation_batches SET member_run_ids=? WHERE batch_id=?",
                         (json.dumps(list(run_ids)), batch_id))

    def set_evaluation_scope(self, run_id: str, scope: str) -> None:
        """Record what the run was judged on: the full answer or its shape only."""
        with self.db.transaction() as conn:
            conn.execute("UPDATE runs SET evaluation_scope=? WHERE run_id=?", (scope, run_id))

    def attach_batch_members(self, batch_id: str, run_ids: list[str]) -> int:
        """Attach the runs that exist now; the rest can be attached later."""
        attached = 0
        with self.db.transaction() as conn:
            for run_id in run_ids:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO evaluation_members(batch_id, run_id) "
                    "SELECT ?, run_id FROM runs WHERE run_id=?", (batch_id, run_id))
                attached += cur.rowcount or 0
        return attached

    def finish_evaluation_batch(self, batch_id: str, status: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE evaluation_batches SET status=?, finished_at=? WHERE batch_id=?",
                (status, utcnow(), batch_id))

    def evaluation_batches(self) -> list[dict[str, Any]]:
        rows = [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM evaluation_batches ORDER BY created_at, batch_id")]
        for row in rows:
            row["member_run_ids"] = json.loads(row["member_run_ids"])
        return rows

    def evaluation_batch(self, batch_id: str) -> dict[str, Any] | None:
        for row in self.evaluation_batches():
            if row["batch_id"] == batch_id:
                return row
        return None

    # ---------- evaluation plan slots ----------
    def create_evaluation_slots(self, batch_id: str, slots: list[dict[str, Any]]) -> None:
        """Write the whole plan before any run starts; a failed start keeps its slot."""
        with self.db.transaction() as conn:
            for slot in slots:
                conn.execute(
                    "INSERT INTO evaluation_slots(batch_id, slot_id, task_id, task_version, "
                    "attempt_index, planned_config_digest, slot_status, run_id, started_at, "
                    "finished_at, error_reason, replacement_for) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(batch_id, slot_id) DO UPDATE SET "
                    "slot_status=excluded.slot_status, run_id=excluded.run_id, "
                    "started_at=excluded.started_at, finished_at=excluded.finished_at, "
                    "error_reason=excluded.error_reason",
                    (batch_id, slot["slot_id"], slot.get("task_id"), slot.get("task_version"),
                     int(slot.get("attempt_index", 0)), slot.get("planned_config_digest", ""),
                     slot.get("slot_status", "planned"), slot.get("run_id"),
                     slot.get("started_at"), slot.get("finished_at"), slot.get("error_reason"),
                     slot.get("replacement_for")))

    def update_evaluation_slot(self, batch_id: str, slot_id: str, **fields: Any) -> None:
        if not fields:
            return
        columns = ", ".join(f"{key}=?" for key in fields)
        with self.db.transaction() as conn:
            conn.execute(f"UPDATE evaluation_slots SET {columns} WHERE batch_id=? AND slot_id=?",
                         (*fields.values(), batch_id, slot_id))

    def evaluation_slots(self, batch_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM evaluation_slots WHERE batch_id=? ORDER BY attempt_index, slot_id",
            (batch_id,))]

    def artifacts(self, run_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM artifacts WHERE run_id=? ORDER BY created_at, artifact_id", (run_id,))]

    def register_artifact(self, run_id: str, uri: str, digest: str = "", kind: str = "",
                          size_bytes: int = 0, relative_key: str = "") -> None:
        artifact_id = uri.rsplit("/", 1)[-1] or uri
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO artifacts VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(run_id, artifact_id) DO UPDATE SET "
                "size_bytes=excluded.size_bytes, relative_key=excluded.relative_key",
                (run_id, artifact_id, uri, digest, kind, int(size_bytes), relative_key, utcnow()))

    def validations(self, run_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM validations WHERE run_id=? ORDER BY created_at, validation_id", (run_id,))]

    def model_calls(self, run_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM model_calls WHERE run_id=? ORDER BY created_at, request_id", (run_id,))]

    def tool_calls(self, run_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM tool_calls WHERE run_id=? ORDER BY started_at, tool_call_id", (run_id,))]

    def usage_summary_all(self) -> dict[str, Any]:
        """The usage of every run: requests, repairs, retries and unknown usage apart."""
        out = {"input_tokens": 0, "output_tokens": 0, "requests": 0, "reported": 0,
               "estimated": 0, "unknown": 0, "errors": 0, "repairs": 0}
        for run in self.list_runs(limit=10_000):
            summary = self.usage_summary(str(run["run_id"]))
            for key in out:
                out[key] += int(summary.get(key, 0) or 0)
        return out

    def evaluation_slots_all(self) -> list[dict[str, Any]]:
        """Every planned slot of every batch."""
        return [dict(r) for r in self.db.conn.execute(
            "SELECT * FROM evaluation_slots ORDER BY batch_id, attempt_index, slot_id")]

    def usage_summary(self, run_id: str) -> dict[str, Any]:
        """Token totals by usage source; unknown usage is counted, never filled with zero."""
        out = {"input_tokens": 0, "output_tokens": 0, "requests": 0, "reported": 0,
               "estimated": 0, "unknown": 0, "errors": 0, "repairs": 0}
        for call in self.model_calls(run_id):
            out["requests"] += 1
            source = call["usage_source"]
            out[source if source in ("reported", "estimated") else "unknown"] += 1
            out["input_tokens"] += int(call["input_tokens"] or 0)
            out["output_tokens"] += int(call["output_tokens"] or 0)
            out["errors"] += 1 if call["error_code"] else 0
            out["repairs"] += 1 if call["purpose"] != "action" else 0
        return out

    def incomplete_tool_calls(self, run_id: str) -> list[dict[str, Any]]:
        return [c for c in self.tool_calls(run_id) if c["status"] in ("RUNNING", "UNKNOWN")]

    def chain_valid(self, run_id: str) -> bool:
        """Recompute the stored chain; legacy lines keep their original digest fields."""
        prev = "0" * 64
        for row in self.db.conn.execute(
                "SELECT seq, event_id, event_type, call_state, prev_hash, hash, hash_version, payload "
                "FROM events WHERE run_id=? ORDER BY seq", (run_id,)):
            if row["prev_hash"] != prev:
                return False
            payload = {"event_id": row["event_id"], "run_id": run_id, "seq": row["seq"],
                       "event_type": row["event_type"], "data": json.loads(row["payload"]),
                       "call_state": row["call_state"], "prev_hash": row["prev_hash"]}
            if row["hash_version"] == "ctf-sha256-v1":
                payload["hash_version"] = row["hash_version"]
            if event_digest(payload) != row["hash"]:
                return False
            prev = row["hash"]
        return True

    # ---------- helpers ----------
    @staticmethod
    def _decode(run: dict[str, Any]) -> dict[str, Any]:
        if isinstance(run.get("usage"), str):
            run["usage"] = json.loads(run["usage"] or "{}")
        return run

    @staticmethod
    def _event_row(row) -> dict[str, Any]:
        d = dict(row)
        d["payload"] = json.loads(d.pop("payload") or "{}")
        return d

    def close(self) -> None:
        with _WRITERS_LOCK:
            for key in [k for k, owner in _WRITERS.items() if owner == self._owner_token]:
                _WRITERS.pop(key, None)
        self.db.close()


class SqliteRunStore(RunStore):
    """Formal repository: only records produced by a real Gateway call."""


class TestRepository(RunStore):
    """Mock/fixture executions live here and never appear in the formal repository."""

    origin = "test"
    kind = "test"
