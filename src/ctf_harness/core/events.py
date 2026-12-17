"""Append-only JSONL event log with prev-hash chain (design doc §9.2, §9.3).

Each event is mirrored to an optional sink (the SQLite repository) right after the
line is written, so the database and the export never disagree on a sequence.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from typing import Callable

from ..models.events import Event, EventType, event_level, event_digest


class EventLog:
    def __init__(self, path: Path, run_id: str, sink: Callable[[Event], None] | None = None):
        self.path = path
        self.run_id = run_id
        self.sink = sink
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._seq = 0
        self._last_hash = "0" * 64
        self._export_watermark = 0
        # A process killed mid-write leaves a half line. Refusing to open the log
        # would make the run unreadable exactly when it needs to be recovered.
        self.truncated_tail = False
        if self.path.exists():
            lines = [line for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
            good: list[str] = []
            for index, line in enumerate(lines):
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    if index != len(lines) - 1:
                        raise  # a broken line in the middle is corruption, not a crash
                    self.truncated_tail = True
                    break
                good.append(line)
                self._seq = max(self._seq, int(obj.get("seq", 0)))
                self._last_hash = obj.get("hash", self._last_hash)
            if self.truncated_tail:
                # The fragment was never a committed event (the database is
                # written first), so dropping it loses nothing - and leaving it
                # would make the next appended line unparsable too.
                tmp = self.path.with_suffix(self.path.suffix + ".repair")
                tmp.write_text("\n".join(good) + ("\n" if good else ""), encoding="utf-8")
                tmp.replace(self.path)

    def append(
        self,
        event_type: EventType,
        data: dict[str, Any] | None = None,
        call_state: str | None = None,
    ) -> Event:
        self._seq += 1
        payload = {
            "event_id": f"EVT-{self._seq:04d}",
            "run_id": self.run_id,
            "seq": self._seq,
            "event_type": event_type.value,
            "data": data or {},
            "call_state": call_state,
            "prev_hash": self._last_hash,
            # Hash-chain version marker: the digest below covers only these fields.
            "hash_version": "ctf-sha256-v1",
        }
        digest = event_digest(payload)
        payload["hash"] = digest
        event = Event(**{**payload, "hash": digest, "level": event_level(event_type)})
        # The database is the source of truth: it is committed before the export,
        # so a tool result is never reported before its event is stored.
        if self.sink is not None:
            self.sink(event)
        self._export(event)
        return event

    def _export(self, event: Event) -> None:
        """Write the committed event to the JSONL export and move the watermark."""
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(event.model_dump_json() + "\n")
        self._last_hash = event.hash
        self._export_watermark = event.seq

    @property
    def export_watermark(self) -> int:
        """The sequence number of the last exported event."""
        return getattr(self, "_export_watermark", self._seq)

    def verify_export(self) -> bool:
        """The export must contain every committed event, with no gap below the last one.

        Comparing only the highest sequence number let a log that lost an event
        in the middle pass, so the gaps are what is checked here.
        """
        if not self.path.exists():
            return self.export_watermark == 0
        seqs: list[int] = []
        lines = [line for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        for index, line in enumerate(lines):
            try:
                seqs.append(int(json.loads(line).get("seq", 0)))
            except json.JSONDecodeError:
                if index != len(lines) - 1:
                    return False
        if not seqs:
            return self.export_watermark == 0
        seqs.sort()
        if seqs != list(range(seqs[0], seqs[-1] + 1)):
            return False
        return seqs[-1] >= self.export_watermark

    def read_all(self) -> list[Event]:
        if not self.path.exists():
            return []
        lines = [line for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        events: list[Event] = []
        for index, line in enumerate(lines):
            try:
                events.append(Event(**json.loads(line)))
            except json.JSONDecodeError:
                if index != len(lines) - 1:
                    raise
        return events

    def verify_chain(self) -> bool:
        """Detect accidental modification of the append-only log."""
        prev = "0" * 64
        for event in self.read_all():
            if event.prev_hash != prev:
                return False
            payload = {
                "event_id": event.event_id,
                "run_id": event.run_id,
                "seq": event.seq,
                "event_type": event.event_type.value,
                "data": event.data,
                "call_state": event.call_state,
                "prev_hash": event.prev_hash,
            }
            # Legacy lines were digested without the version marker.
            if "hash_version" in event.model_fields_set:
                payload["hash_version"] = event.hash_version
            if event_digest(payload) != event.hash:
                return False
            prev = event.hash
        return True

    def incomplete_calls(self) -> list[Event]:
        """Events with RUNNING call_state that never reached COMPLETED (-> UNKNOWN on resume)."""
        events = self.read_all()
        completed_ids = {e.data.get("tool_call_id") for e in events if e.call_state == "COMPLETED"}
        return [
            e for e in events
            if e.call_state == "RUNNING" and e.data.get("tool_call_id") not in completed_ids
        ]
