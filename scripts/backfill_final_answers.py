#!/usr/bin/env python3
"""Give a successful run back the answer it was successful with.

A run that the judge accepted has an answer: the value the judge accepted.
Older records kept that value in the run's own state but never wrote it into
the run row, so the console showed "成功" and no answer at all.

The value is not decided here: it is read from the run's own record and
cross-checked against the candidate the judge accepted.  A run whose two
records disagree is left alone and reported.

    python3 scripts/backfill_final_answers.py            # what would change
    python3 scripts/backfill_final_answers.py --apply    # write it
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from ctf_harness.storage.database import Database
from ctf_harness.storage.repository import RunStore


def _state_answer(run_dir: Path) -> str:
    path = run_dir / "state.json"
    if not path.exists():
        return ""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(state.get("final_answer") or "").strip()


def _accepted_candidate(store: RunStore, run_id: str) -> str:
    row = store.db.conn.execute(
        "SELECT candidate_value FROM run_candidates WHERE run_id=? AND independent_verdict='accepted'",
        (run_id,)).fetchone()
    return str(row[0]).strip() if row else ""


def _backup(db_path: Path) -> Path:
    """A copy that can be opened on its own (the write-ahead log comes along)."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = db_path.parent / "backups" / (stamp + "-final-answers.sqlite3")
    source = sqlite3.connect(str(db_path))
    try:
        copy = sqlite3.connect(str(target))
        try:
            source.backup(copy)
        finally:
            copy.close()
    finally:
        source.close()
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(ROOT / "var" / "runtime" / "harness.sqlite3"))
    parser.add_argument("--runs", default=str(ROOT / "var" / "runs"))
    parser.add_argument("--apply", action="store_true",
                        help="write the answers (the default is a dry run)")
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    runs_dir = Path(args.runs)
    if not db_path.exists():
        print("no database at %s" % db_path)
        return 1

    db = Database(db_path)
    store = RunStore(db)
    rows = db.conn.execute(
        "SELECT run_id FROM runs WHERE status='SUCCEEDED' "
        "AND (final_answer IS NULL OR final_answer='') ORDER BY created_at").fetchall()
    run_ids = [str(row[0]) for row in rows]
    if not run_ids:
        print("every successful run already carries its answer")
        return 0

    writable: list[tuple[str, str]] = []
    for run_id in run_ids:
        answer = _accepted_candidate(store, run_id)
        own = _state_answer(runs_dir / run_id)
        if not answer:
            print("%s: no accepted candidate" % run_id)
            continue
        if own and own != answer:
            print("%s: the run record and the judge disagree - left alone" % run_id)
            continue
        writable.append((run_id, answer))

    print("\n%d of %d successful runs would get their answer back" % (len(writable), len(run_ids)))
    if not args.apply:
        print("dry run: nothing was written")
        return 0

    print("backup: %s" % _backup(db_path))
    with store.db.transaction() as conn:
        for run_id, answer in writable:
            conn.execute("UPDATE runs SET final_answer=? WHERE run_id=? AND status='SUCCEEDED'",
                         (answer, run_id))
    print("wrote %d answers" % len(writable))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
