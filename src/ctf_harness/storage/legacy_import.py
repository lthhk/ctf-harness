"""Import legacy `runs/<id>` directories into the formal repository (design doc §9.4).

Reads the manifest first to decide the origin, then checks the terminal state and
the events. Mock runs are counted and excluded; real-model records that never
reached a terminal state go to the diagnostics directory, not to the formal
repository. Importing twice changes nothing.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ..models.events import Event
from ..models.run import (LEGACY_UNVERIFIED_REASON, RETIRED_STATUSES, StopCode, VerificationStatus,
                           normalize_status)
from .database import utcnow
from .repository import TERMINAL_STATUSES, RunStore

TEST_BACKENDS = {"mock"}
TERMINAL_EVENTS = {"run.succeeded", "run.exhausted", "run.failed", "run.cancelled",
                   "run.stopped", "run.interrupted", "run.finished"}
_HASHED_FILES = ("run_manifest.json", "events.jsonl", "state.json", "report.md",
                 "challenge_snapshot.json")


@dataclass
class ImportItem:
    run_id: str
    challenge_id: str = ""
    action: str = "diagnostic"  # import | skip | diagnostic | excluded
    reason: str = ""
    origin: str = "unconfirmed"
    events: int = 0
    source_dir: str = ""
    digest: str = ""
    diagnostics: list[str] = field(default_factory=list)


def _digest_of(parts: list[tuple[str, str]]) -> str:
    h = hashlib.sha256()
    for name, digest in sorted(parts):
        h.update(name.encode())
        h.update(digest.encode())
    return h.hexdigest()


def run_digest(run_dir: Path) -> str:
    """Content digest of the record files plus the attempts; the workspace is not covered."""
    parts: list[tuple[str, str]] = []
    for name in _HASHED_FILES:
        path = run_dir / name
        if path.is_file():
            parts.append((name, hashlib.sha256(path.read_bytes()).hexdigest()))
    for path in sorted((run_dir / "attempts").glob("*.json")) if (run_dir / "attempts").is_dir() else []:
        parts.append((f"attempts/{path.name}", hashlib.sha256(path.read_bytes()).hexdigest()))
    return _digest_of(parts)


class LegacyImporter:
    def __init__(self, runs_root: Path, store: RunStore, diagnostics_dir: Path | None = None):
        self.runs_root = Path(runs_root)
        self.store = store
        self.diagnostics_dir = Path(diagnostics_dir) if diagnostics_dir else None

    # ---------- planning ----------
    def plan(self) -> list[ImportItem]:
        items: list[ImportItem] = []
        if not self.runs_root.exists():
            return items
        for run_dir in sorted(self.runs_root.iterdir()):
            if not run_dir.is_dir():
                continue
            manifest_path = run_dir / "run_manifest.json"
            if not manifest_path.exists():
                continue  # not a run record (attachments, exports, scratch directories)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            backend = str(manifest.get("backend_name", ""))
            item = ImportItem(
                run_id=run_dir.name, challenge_id=str(manifest.get("challenge_id", "")),
                origin="test" if backend in TEST_BACKENDS else "real_model",
                events=_count_events(run_dir / "events.jsonl"),
                source_dir=str(run_dir), digest=run_digest(run_dir))
            if item.origin == "test":
                item.action, item.reason = "excluded", "mock execution: not evidence of capability"
            else:
                item.diagnostics = _terminal_diagnostics(run_dir)
                if item.diagnostics:
                    item.action, item.reason = "diagnostic", "missing terminal state"
                else:
                    item.action, item.reason = "import", "complete real-model record"
            items.append(item)
        return items

    # ---------- execution ----------
    def run(self, dry_run: bool = False) -> dict[str, Any]:
        items = self.plan()
        summary: dict[str, Any] = {
            "runs_root": str(self.runs_root),
            "real_model": {"imported": 0, "unchanged": 0, "missing_terminal": 0, "events": 0,
                           "conflicts": 0},
            "test_excluded": 0, "unconfirmed": 0, "dry_run": dry_run, "items": [],
        }
        for item in items:
            if item.action == "import":
                if dry_run:
                    summary["real_model"]["imported"] += 1
                    summary["real_model"]["events"] += item.events
                    summary["items"].append(asdict(item))
                    continue
                item = self.import_run(item)
                if item.action == "conflict":
                    summary["real_model"]["conflicts"] = summary["real_model"].get("conflicts", 0) + 1
                    continue
                key = "unchanged" if item.action == "skip" else "imported"
                summary["real_model"][key] += 1
                summary["real_model"]["events"] += item.events if key == "imported" else 0
            elif item.action == "excluded":
                summary["test_excluded"] += 1
            elif item.origin == "real_model":
                summary["real_model"]["missing_terminal"] += 1
                if self.diagnostics_dir and not dry_run:
                    self.diagnostics_dir.mkdir(parents=True, exist_ok=True)
                    (self.diagnostics_dir / f"{item.run_id}.json").write_text(
                        json.dumps(asdict(item), ensure_ascii=False, indent=2), encoding="utf-8")
            else:
                summary["unconfirmed"] += 1
                if self.diagnostics_dir and not dry_run:
                    self.diagnostics_dir.mkdir(parents=True, exist_ok=True)
                    (self.diagnostics_dir / f"{item.run_id}.json").write_text(
                        json.dumps(asdict(item), ensure_ascii=False, indent=2), encoding="utf-8")
            summary["items"].append(asdict(item))
        return summary

    def import_run(self, item: ImportItem) -> ImportItem:
        run_dir = Path(item.source_dir)
        existing = self._existing(item.run_id)
        if existing is not None and existing.get("import_digest") == item.digest:
            item.action, item.reason = "skip", "already imported with the same digest"
            return item
        if existing is not None:
            # Same run id, different content: the stored record is kept and the
            # difference is reported instead of silently overwritten.
            item.action = "conflict"
            item.reason = (f"run id already imported with a different digest "
                           f"({str(existing.get('import_digest'))[:12]} != {item.digest[:12]})")
            return item
        manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
        state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
        events = [Event(**json.loads(line)) for line in
                  (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        budget = state.get("budget", {}) or {}
        status = str(state.get("status", ""))
        # A record written before the retired state was removed is imported as
        # what it really means: the run ended without an accepted answer.
        # Importing it as a success is not an option - only the acceptance
        # rule may say that.
        retired = status in RETIRED_STATUSES
        status = normalize_status(status)
        flag_status = str(state.get("flag_status", ""))
        # A legacy "accepted" flag is kept as a label; it never becomes VERIFIED.
        raw_verification = state.get("verification_status")
        verification = (
            VerificationStatus.UNAVAILABLE if flag_status == "accepted"
            else VerificationStatus(raw_verification) if raw_verification in VerificationStatus.__members__
            else VerificationStatus.NOT_CHECKED)
        stop_code = _stop_code(state.get("stop_code"), state.get("failure_reason"))
        reason = str(state.get("failure_reason") or "")
        if retired:
            stop_code = stop_code or StopCode.CANDIDATE_REJECTED
            reason = (reason + "; " if reason else "") + LEGACY_UNVERIFIED_REASON
        if flag_status == "accepted":
            reason = (reason + "; " if reason else "") + "legacy flag_status=accepted: no independent verdict"
        with self.store.db.transaction() as conn:
            self.store.insert_legacy_run(conn, {
                "run_id": item.run_id, "challenge_id": item.challenge_id,
                "model_id": str(manifest.get("model_id", "")), "execution_origin": "real_model",
                "source": "legacy", "ingest_method": "imported", "evaluation_scope": "full",
                "status": status, "verification_status": verification.value,
                "reason": reason, "stop_code": stop_code.value if stop_code else None,
                "interaction": "autonomous", "revision": 1, "last_seq": max((e.seq for e in events), default=0),
                "usage": json.dumps(budget), "todo_count": 0, "import_digest": item.digest,
                "legacy_flag_status": flag_status or None,
                "created_at": str(manifest.get("created_at") or utcnow()),
                "ended_at": str(state.get("updated_at") or utcnow()), "updated_at": utcnow(),
            }, manifest)
        self.store._last_seq.pop(item.run_id, None)
        for event in events:  # the legacy chain is stored exactly as written
            self.store.ingest(event)
        item.action, item.reason, item.events = "import", "imported", len(events)
        return item

    def _existing(self, run_id: str) -> dict[str, Any] | None:
        row = self.store.db.conn.execute(
            "SELECT run_id, import_digest FROM runs WHERE run_id=?", (run_id,)).fetchone()
        return dict(row) if row else None

def _count_events(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def _terminal_diagnostics(run_dir: Path) -> list[str]:
    """Reasons why this record cannot be treated as a complete run."""
    problems: list[str] = []
    state_path = run_dir / "state.json"
    status = None
    if not state_path.exists():
        problems.append("state.json missing")
    else:
        status = json.loads(state_path.read_text(encoding="utf-8")).get("status")
        if status not in TERMINAL_STATUSES:
            problems.append(f"state status is {status}, not terminal")
    last = None
    events_path = run_dir / "events.jsonl"
    if events_path.exists():
        for line in events_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                last = json.loads(line).get("event_type")
    if last not in TERMINAL_EVENTS:
        problems.append(f"last event is {last}, not terminal")
    return problems


def _stop_code(value: Any, reason: Any) -> StopCode | None:
    for candidate in (value, reason):
        if not candidate:
            continue
        try:
            return StopCode(str(candidate))
        except ValueError:
            continue
    return None
