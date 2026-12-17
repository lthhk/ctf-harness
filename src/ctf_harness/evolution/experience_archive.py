"""Experience archive (design doc §8.3).

A run becomes an experience record only when it was a real-model, autonomous
execution: a Mock record or a human-assisted run is never archived. The record
keeps the source run, the verification status, the stop reason and the failure
attribution, so it can be mined later without re-running anything.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..evaluation.metrics import RunRecord, attribute_failure
from ..evaluation.records import record_from_store
from ..storage.repository import RunStore


class ArchiveError(RuntimeError):
    """The run cannot be archived."""


def archive_run(store: RunStore, run_id: str, corpus_root: Path,
                record: RunRecord | None = None) -> Path:
    """Write the experience record of one run and return its path."""
    if record is None:
        record = record_from_store(store, run_id)
    if record.execution_origin != "real_model":
        raise ArchiveError(
            f"run {run_id} is not a real-model execution ({record.execution_origin}); "
            "Mock and assisted runs are never archived")
    if record.interaction != "autonomous":
        raise ArchiveError(f"run {run_id} was human-assisted; it is not an autonomous result")

    events = store.events(run_id, 0, 10_000)
    tool_calls = store.tool_calls(run_id)
    payload: dict[str, Any] = {
        "schema_version": 1,
        "source_run": run_id,
        "challenge_id": record.challenge_id,
        "task_id": record.task_id,
        "model_id": record.model_id,
        "model_revision": record.model_revision,
        "config_digest": record.config_digest,
        "task_digest": record.task_digest,
        "run_status": record.status,
        "verification_status": record.verification_status,
        "verified": record.verification_status == "VERIFIED",
        "stop_code": record.stop_code,
        "failure_attribution": attribute_failure(record),
        "usage": {
            "input_tokens": record.input_tokens,
            "output_tokens": record.output_tokens,
            "model_requests": record.model_requests,
            "tool_calls": record.tool_calls,
            "usage_unknown_calls": record.usage_unknown,
        },
        "tools": [
            {"tool_call_id": c["tool_call_id"], "tool": c["tool_name"], "status": c["status"],
             "exit_code": c["exit_code"], "error_category": c["error_category"]}
            for c in tool_calls
        ],
        "event_types": sorted({e["event_type"] for e in events}),
        "event_count": len(events),
    }
    corpus_root.mkdir(parents=True, exist_ok=True)
    path = corpus_root / f"{run_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
                    encoding="utf-8")
    return path
