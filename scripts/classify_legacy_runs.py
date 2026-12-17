"""Classify legacy run directories under runs/ (read-only).

Real-model records are split into complete runs and runs that never reached a
terminal state; mock runs are counted but excluded from the real-model figures.
Flag candidates are never printed.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

TEST_BACKENDS = {"mock"}
TERMINAL_EVENTS = {"run.succeeded", "run.exhausted", "run.failed", "run.cancelled"}
TERMINAL_STATUSES = {"SUCCEEDED", "EXHAUSTED", "FAILED", "CANCELLED"}


@dataclass
class RunRecord:
    run_id: str
    origin: str
    backend_name: str
    challenge_id: str
    classification: str
    events: int = 0
    status: str | None = None
    failure_reason: str | None = None
    last_event: str | None = None
    diagnostics: list[str] = field(default_factory=list)


def _read_events(path: Path) -> tuple[int, str | None]:
    count, last = 0, None
    if not path.exists():
        return count, last
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                count += 1
                last = json.loads(line).get("event_type")
    return count, last


def classify(run_dir: Path) -> RunRecord:
    manifest = json.loads((run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    backend = str(manifest.get("backend_name", ""))
    origin = "test" if backend in TEST_BACKENDS else "real_model"
    events, last_event = _read_events(run_dir / "events.jsonl")
    record = RunRecord(
        run_id=run_dir.name,
        origin=origin,
        backend_name=backend,
        challenge_id=str(manifest.get("challenge_id", "")),
        classification="mock_excluded",
        events=events,
        last_event=last_event,
    )
    if origin == "test":
        return record

    state_path = run_dir / "state.json"
    if not state_path.exists():
        record.diagnostics.append("state.json missing")
    else:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        record.status = state.get("status")
        record.failure_reason = state.get("failure_reason")
        if record.status not in TERMINAL_STATUSES:
            record.diagnostics.append(f"state status is {record.status}, not terminal")
    if last_event not in TERMINAL_EVENTS:
        record.diagnostics.append(f"last event is {last_event}, not terminal")
    record.classification = "complete" if not record.diagnostics else "missing_terminal"
    return record


def classify_root(runs_root: Path) -> dict:
    records = [
        classify(d)
        for d in sorted(runs_root.iterdir())
        if d.is_dir() and (d / "run_manifest.json").exists()
    ]
    real = [r for r in records if r.origin == "real_model"]
    return {
        "runs_root": str(runs_root),
        "total": len(records),
        "real_model": {
            "total": len(real),
            "complete": sum(r.classification == "complete" for r in real),
            "complete_events": sum(r.events for r in real if r.classification == "complete"),
            "missing_terminal": sum(r.classification == "missing_terminal" for r in real),
        },
        "test": {"total": sum(r.origin == "test" for r in records)},
        "runs": records,
    }


def render(summary: dict) -> str:
    real = summary["real_model"]
    lines = [
        f"历史 Run 分类（{summary['runs_root']}，共 {summary['total']} 条）",
        f"  real_model      : {real['total']}",
        f"    complete          : {real['complete']} ({real['complete_events']} events)",
        f"    missing_terminal   : {real['missing_terminal']}",
        f"  test (mock)     : {summary['test']['total']}（排除，不作为能力证据）",
        "",
    ]
    for r in summary["runs"]:
        if r["origin"] != "real_model":
            continue
        detail = r["failure_reason"] or r["status"] or "-"
        lines.append(f"  {r['run_id']}  {r['challenge_id']:<12} {r['classification']:<16} "
                     f"events={r['events']:<3} status={detail}")
        for d in r["diagnostics"]:
            lines.append(f"      - {d}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-root", type=Path, default=Path("runs"))
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    args = parser.parse_args()
    summary = classify_root(args.runs_root)
    records = [asdict(r) for r in summary.pop("runs")]
    if args.json:
        summary["runs"] = records
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        summary["runs"] = records
        print(render(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
