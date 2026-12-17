#!/usr/bin/env python3
"""Re-judge the runs that ended in the retired "completed but unverified" state.

A run that delivered a candidate nobody judged used to end in a state that
meant "it ended, nobody knows".  That state is retired: a run that ends is
either solved or it is not.  These records are judged again under the rule
that applies now - the value has to appear in the bytes the target itself
returned - and the verdict is written back with the artifact that carried it.

The script never invents a success.  A run is promoted only when the value is
found in an artifact of the target, and that artifact is recorded as the
evidence of the verdict.  A run whose judge refused it ends as stopped, with
the refusal as its reason.

    python3 scripts/normalize_legacy_runs.py            # what would change
    python3 scripts/normalize_legacy_runs.py --apply    # write the verdicts
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from ctf_harness.core.events import EventLog
from ctf_harness.evaluation.metrics import classify_failure
from ctf_harness.models.agent import Attempt, Candidate, Evidence, EvidenceKind, FlagValidation
from ctf_harness.models.artifact import Artifact
from ctf_harness.models.challenge import ChallengeSpec
from ctf_harness.models.events import EventType
from ctf_harness.models.run import (LEGACY_UNVERIFIED_REASON, RunManifest, RunState, RunStatus,
                                    StopCode, VerificationStatus, normalize_status)
from ctf_harness.report.generator import ReportGenerator
from ctf_harness.storage.database import Database
from ctf_harness.storage.repository import RunStore
from ctf_harness.verify.target_output import TARGET_OUTPUT_VERSION, find_in_target_output

EVIDENCE_KINDS = {"tool_output": EvidenceKind.tool_output,
                  "file_artifact": EvidenceKind.file_artifact,
                  "network_exchange": EvidenceKind.network_exchange,
                  "debugger_observation": EvidenceKind.debugger_observation}


class DiskStore:
    """The artifact store of a finished run, read back from the disk."""

    def __init__(self, rows: list[Any], run_dir: Path):
        self._items = [Artifact(artifact_id=row["artifact_id"], uri=row["uri"], sha256=row["digest"],
                                kind=row["kind"], path=row["relative_key"],
                                size_bytes=row["size_bytes"], run_id=row["run_id"])
                       for row in rows]
        self._dir = run_dir / "artifacts" / "sha256"

    def all_artifacts(self) -> list[Artifact]:
        return list(self._items)

    def get(self, uri: str) -> bytes | None:
        digest = str(uri).rsplit("/", 1)[-1]
        path = self._dir / digest
        try:
            return path.read_bytes()
        except OSError:
            return None


@dataclass
class Judgement:
    """What the acceptance rule says about one run."""

    run_id: str
    candidate: str
    accepted: bool
    kind: str  # independent | target_output
    evidence_ref: str
    detail: str


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _attempts(run_dir: Path) -> list[dict[str, Any]]:
    attempts_dir = run_dir / "attempts"
    if not attempts_dir.exists():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(attempts_dir.glob("A-*.json")):
        record = _read_json(path)
        if record:
            out.append(record)
    return out


def _candidate_of(state: dict[str, Any], store: RunStore, run_id: str) -> str:
    """The value the run delivered."""
    candidate = str(state.get("candidate_flag") or "").strip()
    if candidate:
        return candidate
    rows = store.db.conn.execute(
        "SELECT candidate_value FROM run_candidates WHERE run_id=? ORDER BY created_at",
        (run_id,)).fetchall()
    return str(rows[-1][0]).strip() if rows else ""


def _independent_verdict(store: RunStore, run_id: str) -> str | None:
    """The verdict of an independent judge, when the run had one."""
    rows = store.db.conn.execute(
        "SELECT verdict FROM validations WHERE run_id=? AND kind='independent' ORDER BY created_at",
        (run_id,)).fetchall()
    if not rows:
        return None
    for row in rows:
        if str(row[0]).upper() in ("VERIFIED", "ACCEPTED"):
            return "accepted"
    return "rejected"


def _already_judged(store: RunStore, run_id: str) -> bool:
    """Whether this record carries the verdict of a former re-judgement.

    A re-judgement leaves a validation record and a terminal event that says
    so, so a second run of the script does not judge the same record twice.
    """
    row = store.db.conn.execute(
        "SELECT 1 FROM validations WHERE run_id=? AND validation_id='FV-LEGACY-1'",
        (run_id,)).fetchone()
    if row is not None:
        return True
    event = store.db.conn.execute(
        "SELECT 1 FROM events WHERE run_id=? AND payload LIKE '%\"rejudged\": true%'",
        (run_id,)).fetchone()
    return event is not None


def _judge(store: RunStore, run_id: str, run_dir: Path) -> Judgement | None:
    """Judge one run under the rule that applies now."""
    state = _read_json(run_dir / "state.json")
    candidate = _candidate_of(state, store, run_id)
    if not candidate:
        return None
    independent = _independent_verdict(store, run_id)
    if independent is not None:
        # The judge of that day already spoke.  Its verdict stands: the run
        # ended without an accepted answer.
        return Judgement(run_id=run_id, candidate=candidate, accepted=independent == "accepted",
                         kind="independent", evidence_ref="",
                         detail="the independent judge refused the value")
    rows = store.db.conn.execute(
        "SELECT * FROM artifacts WHERE run_id=?", (run_id,)).fetchall()
    artifacts = DiskStore(rows, run_dir)
    uri = find_in_target_output(candidate, artifacts, _attempts(run_dir))
    detail = "the value is in the bytes the target returned" if uri else "the target never returned the value"
    return Judgement(run_id=run_id, candidate=candidate, accepted=bool(uri),
                     kind="target_output", evidence_ref=uri or "", detail=detail)


def _candidate_hash(state: dict[str, Any], candidate: str) -> str:
    """The digest of the delivered value, the way the judges record it."""
    for cand in state.get("candidates") or []:
        if cand.get("candidate_value") == candidate and cand.get("candidate_hash"):
            return str(cand["candidate_hash"])
    return "sha256:" + hashlib.sha256(candidate.encode("utf-8")).hexdigest()


def _coerce_state(raw: dict[str, Any]) -> RunState:
    """The state of a run that was written by an older harness."""
    data = {key: value for key, value in raw.items() if key in RunState.model_fields}
    data["status"] = normalize_status(data.get("status"))
    kept = []
    for cand in raw.get("candidates") or []:
        kept.append({key: value for key, value in cand.items() if key in Candidate.model_fields})
    data["candidates"] = kept
    return RunState.model_validate(data)


def _evidence(run_id: str, attempts: list[dict[str, Any]], kinds: dict[str, str]) -> list[Evidence]:
    """The artifacts the run looked at, in the order it saw them."""
    out: list[Evidence] = []
    seen: set[str] = set()
    for record in attempts:
        summary = str(record.get("observation_summary") or "")[:160]
        for ref in record.get("artifact_refs") or []:
            if ref in seen:
                continue
            seen.add(ref)
            out.append(Evidence(
                evidence_id="EV-%03d" % (len(out) + 1),
                kind=EVIDENCE_KINDS.get(kinds.get(ref, ""), EvidenceKind.tool_output),
                run_id=run_id, attempt_id=str(record.get("attempt_id") or "") or None,
                artifact_ref=ref, summary=summary, sha256=str(ref).rsplit("/", 1)[-1]))
    return out


def _attribution(events: list[dict[str, Any]], status: str, verification: str,
                 stop_code: str | None) -> str:
    truncated = sum(1 for event in events
                    if event.get("event_type") == "action.invalid"
                    and (event.get("data") or {}).get("reason") == "output_truncated")
    compactions = sum(1 for event in events if event.get("event_type") == "context.compacted")
    incomplete = sum(1 for event in events
                     if event.get("event_type") == "tool.failed"
                     and (event.get("data") or {}).get("status") == "unknown")
    return classify_failure(status, verification, stop_code, truncated, compactions, incomplete)


def _write_report(run_dir: Path, state: RunState, judgement: Judgement,
                  attempts: list[dict[str, Any]], events: list[dict[str, Any]],
                  kinds: dict[str, str], run_id: str) -> None:
    """The report of a re-judged run, written by the generator of today."""
    spec_raw = {key: value for key, value in _read_json(run_dir / "challenge_snapshot.json").items()
                if key in ChallengeSpec.model_fields}
    manifest_raw = _read_json(run_dir / "run_manifest.json")
    if not spec_raw or not manifest_raw:
        return
    try:
        spec = ChallengeSpec.model_validate(spec_raw)
        manifest = RunManifest.model_validate(manifest_raw)
    except Exception:  # noqa: BLE001 - a report that cannot be written is not a verdict
        return
    parsed: list[Attempt] = []
    for record in attempts:
        try:
            parsed.append(Attempt.model_validate(record))
        except Exception:  # noqa: BLE001
            continue
    candidate_hash = ""
    for cand in state.candidates:
        if cand.candidate_value == judgement.candidate:
            candidate_hash = cand.candidate_hash
            break
    validation = FlagValidation(
        validation_id="FV-LEGACY-1", run_id=run_id, candidate_hash=candidate_hash,
        status="accepted" if judgement.accepted else "rejected", validator_type="local",
        validation_kind="target_output" if judgement.kind == "target_output" else "independent",
        validator_version=TARGET_OUTPUT_VERSION,
        first_seen_artifact_ref=judgement.evidence_ref or None)
    attribution = _attribution(events, state.status.value, state.verification_status.value,
                               state.stop_code.value if state.stop_code else None)
    ReportGenerator(run_dir).render(state, spec, manifest, parsed,
                                    _evidence(run_id, attempts, kinds), validation, attribution)


def _apply(store: RunStore, run_dir: Path, judgement: Judgement) -> str:
    """Write one verdict back: the run row, the candidate, the events, the report."""
    run_id = judgement.run_id
    raw_state = _read_json(run_dir / "state.json")
    if judgement.accepted:
        store.save_snapshot(run_id, status=RunStatus.SUCCEEDED.value,
                            verification_status=VerificationStatus.VERIFIED.value,
                            flag_status="accepted", final_answer=judgement.candidate,
                            stop_code=None, reason="")
    else:
        store.save_snapshot(run_id, status=RunStatus.STOPPED.value,
                            verification_status=VerificationStatus.REJECTED.value,
                            flag_status="rejected", final_answer=None,
                            stop_code=StopCode.CANDIDATE_REJECTED.value,
                            reason=LEGACY_UNVERIFIED_REASON)
    note = "re-judged by the acceptance rule: " + judgement.detail
    with store.db.transaction() as conn:
        conn.execute(
            "UPDATE run_candidates SET independent_verdict=?, "
            "notes=CASE WHEN notes IS NULL OR notes='' THEN ? ELSE notes || char(10) || ? END "
            "WHERE run_id=? AND candidate_value=?",
            ("accepted" if judgement.accepted else "rejected", note, note,
             run_id, judgement.candidate))

    events = []
    events_path = run_dir / "events.jsonl"
    if events_path.exists():
        for line in events_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                events.append(json.loads(line))
    last_seq = int(events[-1].get("seq", 0)) if events else 0
    db_seq = int(store.db.conn.execute(
        "SELECT COALESCE(MAX(seq),0) FROM events WHERE run_id=?", (run_id,)).fetchone()[0])
    if last_seq == db_seq:
        log = EventLog(events_path, run_id, sink=store.ingest)
        if judgement.kind == "target_output":
            log.append(EventType.validation_recorded, {
                "validation_id": "FV-LEGACY-1", "kind": "target_output",
                "verdict": VerificationStatus.VERIFIED.value if judgement.accepted
                else VerificationStatus.REJECTED.value,
                "candidate_hash": _candidate_hash(raw_state, judgement.candidate),
                "validator_ref": "",
                "validator_version": TARGET_OUTPUT_VERSION, "trace": "trace_unverified",
                "first_seen_attempt_id": "", "rejections": 0 if judgement.accepted else 1})
        log.append(EventType.run_succeeded if judgement.accepted else EventType.run_stopped, {
            "status": RunStatus.SUCCEEDED.value if judgement.accepted else RunStatus.STOPPED.value,
            "stop_code": None if judgement.accepted else StopCode.CANDIDATE_REJECTED.value,
            "verification": VerificationStatus.VERIFIED.value if judgement.accepted
            else VerificationStatus.REJECTED.value,
            "rejudged": True})

    # The state file is what the report and the import read: it has to carry
    # the same verdict as the database.
    raw_state["status"] = RunStatus.SUCCEEDED.value if judgement.accepted else RunStatus.STOPPED.value
    raw_state["verification_status"] = (VerificationStatus.VERIFIED.value if judgement.accepted
                                         else VerificationStatus.REJECTED.value)
    raw_state["flag_status"] = "accepted" if judgement.accepted else "rejected"
    raw_state["final_answer"] = judgement.candidate if judgement.accepted else None
    raw_state["stop_code"] = None if judgement.accepted else StopCode.CANDIDATE_REJECTED.value
    raw_state["failure_reason"] = "" if judgement.accepted else LEGACY_UNVERIFIED_REASON
    raw_state["updated_at"] = datetime.now().astimezone().isoformat()
    for cand in raw_state.get("candidates") or []:
        if cand.get("candidate_value") == judgement.candidate:
            cand["independent_verdict"] = "accepted" if judgement.accepted else "rejected"
    (run_dir / "state.json").write_text(
        json.dumps(raw_state, ensure_ascii=False, indent=2), encoding="utf-8")

    kinds = {}
    for row in store.db.conn.execute(
            "SELECT uri, kind FROM artifacts WHERE run_id=?", (run_id,)).fetchall():
        kinds[str(row[0])] = str(row[1])
    _write_report(run_dir, _coerce_state(raw_state), judgement, _attempts(run_dir), events,
                  kinds, run_id)
    return "promoted" if judgement.accepted else "stopped"


def _backup(db_path: Path, run_ids: list[str], runs_dir: Path) -> Path:
    """A copy that can be opened on its own.

    The database runs in WAL mode: a copy of the file alone misses the
    commits that are still in the write-ahead log, so the copy is made
    through SQLite, which brings the log along.
    """
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = db_path.parent / "backups" / (stamp + "-legacy-runs")
    target.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(str(db_path))
    try:
        copy = sqlite3.connect(str(target / db_path.name))
        try:
            source.backup(copy)
        finally:
            copy.close()
    finally:
        source.close()
    for run_id in run_ids:
        source = runs_dir / run_id
        if not source.exists():
            continue
        for name in ("state.json", "report.md"):
            path = source / name
            if path.exists():
                (target / run_id).mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target / run_id / name)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(ROOT / "var" / "runtime" / "harness.sqlite3"))
    parser.add_argument("--runs", default=str(ROOT / "var" / "runs"))
    parser.add_argument("--apply", action="store_true",
                        help="write the verdicts (the default is a dry run)")
    parser.add_argument("--run", action="append", default=[],
                        help="limit the work to these run ids (may be repeated)")
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    runs_dir = Path(args.runs)
    if not db_path.exists():
        print("no database at %s" % db_path)
        return 1

    db = Database(db_path)
    store = RunStore(db)
    rows = db.conn.execute(
        "SELECT run_id FROM runs WHERE status=? OR (status=? AND reason=?) ORDER BY created_at",
        ("COMPLETED_UNVERIFIED", RunStatus.STOPPED.value, LEGACY_UNVERIFIED_REASON)).fetchall()
    run_ids = [str(row[0]) for row in rows]
    if args.run:
        wanted = set(args.run)
        run_ids = [run_id for run_id in run_ids if run_id in wanted]
    if not run_ids:
        print("nothing to re-judge: every run is in the current vocabulary")
        return 0

    judgements: list[Judgement] = []
    for run_id in run_ids:
        if _already_judged(store, run_id):
            print("%s: already re-judged" % run_id)
            continue
        judged = _judge(store, run_id, runs_dir / run_id)
        if judged is None:
            print("%s: no candidate to judge" % run_id)
            continue
        judgements.append(judged)
        mark = "accepted" if judged.accepted else "rejected"
        print("%s: %s -> %s (%s)" % (run_id, judged.kind, mark, judged.detail))

    if not args.apply:
        print("\ndry run: %d runs would be re-judged, nothing was written" % len(judgements))
        return 0

    backup = _backup(db_path, run_ids, runs_dir)
    print("\nbackup: %s" % backup)
    for judged in judgements:
        print("%s: %s" % (judged.run_id, _apply(store, runs_dir / judged.run_id, judged)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
