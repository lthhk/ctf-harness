#!/usr/bin/env python3
"""Delete every run record except the most recent batch's.

"Run record" means the run's own data: its directory under var/runs/ (state,
events, artifacts, manifest, report), its rows in the run repositories, its
per-task log and the copies the old batch kept. The batch summaries and the
reports stay: they are the index and the published evidence, not run data.

Usage: python3 scripts/prune_runs.py [--apply]
"""
from __future__ import annotations

import json
import pathlib
import shutil
import sqlite3
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BATCH = ROOT / "var" / "batch"
KEEP_SUMMARY = BATCH / "summary_rerun.jsonl"
KEEP_SUMMARY_CREDIT = BATCH / "summary_rerun_no_credit.jsonl"
KEEP_LOGS = BATCH / "logs_rerun"

# The tables that belong to a run; they are pruned together with it.
RUN_TABLES = ("events", "messages", "model_calls", "notes", "todos", "tool_calls",
              "validations", "artifacts", "run_candidates", "run_manifests")

APPLY = "--apply" in sys.argv


def tracked_paths() -> set[str]:
    """Repository content: never pruned, whatever the request says."""
    import subprocess

    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True,
                             text=True, timeout=60)
    except Exception:  # noqa: BLE001 - without git nothing is treated as tracked
        return set()
    if out.returncode != 0:
        return set()
    return {line for line in out.stdout.split("\0") if line}


def keep_run_ids() -> set[str]:
    ids: set[str] = set()
    for path in (KEEP_SUMMARY, KEEP_SUMMARY_CREDIT):
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                run_id = json.loads(line).get("run_id")
                if run_id:
                    ids.add(run_id)
    return ids


def plan() -> dict:
    keep = keep_run_ids()
    result: dict = {"keep_run_ids": len(keep), "run_dirs": [], "root_run_dirs": [],
                    "old_logs": 0, "ratelimit_copies": 0, "db_rows": {}}
    runs_root = ROOT / "var" / "runs"
    if runs_root.is_dir():
        for path in sorted(runs_root.iterdir()):
            if path.is_dir() and path.name not in keep:
                result["run_dirs"].append(path)
    tracked = tracked_paths()
    legacy_root = ROOT / "runs"
    if legacy_root.is_dir():
        for path in sorted(legacy_root.iterdir()):
            if not path.is_dir() or path.name in keep:
                continue
            if path.name in ("attachments", "output"):
                continue
            # A directory with tracked files is repository content: it stays.
            prefix = f"runs/{path.name}/"
            if any(name.startswith(prefix) for name in tracked):
                result["protected"] = result.get("protected", 0) + 1
                continue
            result["root_run_dirs"].append(path)
    old_logs = BATCH / "logs"
    if old_logs.is_dir():
        result["old_logs"] = sum(1 for p in old_logs.iterdir() if p.is_file())
    copies = BATCH / "ratelimit_runs"
    if copies.is_dir():
        result["ratelimit_copies"] = sum(1 for p in copies.iterdir() if p.is_dir())
    for db in (ROOT / "var" / "runtime" / "harness.sqlite3", ROOT / "var" / "test" / "harness.sqlite3"):
        if not db.is_file():
            continue
        conn = sqlite3.connect(db)
        rows = conn.execute("SELECT run_id FROM runs").fetchall()
        stale = [r[0] for r in rows if r[0] not in keep]
        result["db_rows"][str(db.relative_to(ROOT))] = len(stale)
        conn.close()
    return result


def apply(plan_result: dict) -> None:
    keep = keep_run_ids()
    for path in plan_result["run_dirs"]:
        shutil.rmtree(path, ignore_errors=True)
    for path in plan_result["root_run_dirs"]:
        shutil.rmtree(path, ignore_errors=True)
    old_logs = BATCH / "logs"
    if old_logs.is_dir():
        shutil.rmtree(old_logs, ignore_errors=True)
    copies = BATCH / "ratelimit_runs"
    if copies.is_dir():
        shutil.rmtree(copies, ignore_errors=True)
    for db in (ROOT / "var" / "runtime" / "harness.sqlite3", ROOT / "var" / "test" / "harness.sqlite3"):
        if not db.is_file():
            continue
        conn = sqlite3.connect(db)
        conn.execute("PRAGMA foreign_keys=ON")
        stale = [r[0] for r in conn.execute("SELECT run_id FROM runs").fetchall() if r[0] not in keep]
        if stale:
            marks = ",".join("?" * len(stale))
            for table in RUN_TABLES:
                conn.execute(f"DELETE FROM {table} WHERE run_id IN ({marks})", stale)
            conn.execute(f"DELETE FROM runs WHERE run_id IN ({marks})", stale)
        if stale:
            marks = ",".join("?" * len(stale))
            conn.execute(f"DELETE FROM evaluation_members WHERE run_id IN ({marks})", stale)
        conn.commit()
        conn.execute("VACUUM")
        conn.close()


def main() -> None:
    result = plan()
    print(f"keep: {result['keep_run_ids']} run ids of the most recent batch")
    print(f"delete: {len(result['run_dirs'])} run directories under var/runs")
    print(f"delete: {len(result['root_run_dirs'])} run directories under runs/")
    print(f"delete: {result['old_logs']} per-task logs of the old batch")
    print(f"delete: {result['ratelimit_copies']} rate-limit run copies")
    if result.get("protected"):
        print(f"keep: {result['protected']} run directories with tracked files (repository content)")
    for name, count in result["db_rows"].items():
        print(f"delete: {count} run rows (and their child rows) in {name}")
    if not APPLY:
        print("\ndry run — pass --apply to delete")
        return
    apply(result)
    print("\ndeleted")


if __name__ == "__main__":
    main()
