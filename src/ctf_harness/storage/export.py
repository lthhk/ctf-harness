"""Export a stored run back to the `runs/<id>` file layout (design doc §9.2).

The database is authoritative; these files are a compatibility export.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .repository import RunStore


def export_run(store: RunStore, run_id: str, out_root: Path) -> Path:
    out = Path(out_root) / run_id
    out.mkdir(parents=True, exist_ok=True)
    snapshot = store.snapshot(run_id)
    manifest = store.get_manifest(run_id)
    (out / "run_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    state = {
        "run_id": run_id,
        "status": snapshot["status"],
        "verification_status": snapshot["verification_status"],
        "stop_code": snapshot["stop_code"],
        "failure_reason": snapshot["reason"],
        "budget": snapshot["usage"],
        "updated_at": snapshot["ended_at"],
        "exported_from": "sqlite",
    }
    (out / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out / "events.jsonl").open("w", encoding="utf-8") as fh:
        after = 0
        while True:
            page = store.events(run_id, after_seq=after, limit=500)
            if not page:
                break
            for row in page:
                fh.write(json.dumps(_event_line(row), ensure_ascii=False, default=str) + "\n")
            after = page[-1]["seq"]
    return out


def _event_line(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "event_id": row["event_id"], "run_id": row["run_id"], "seq": row["seq"],
        "timestamp": row["time"], "event_type": row["event_type"], "data": row["payload"],
        "call_state": row["call_state"], "prev_hash": row["prev_hash"], "hash": row["hash"],
        "hash_version": row["hash_version"],
    }
