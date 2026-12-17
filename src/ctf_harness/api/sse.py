"""SSE feed over the persisted event table (design doc §11.5).

The events table is the single source, so history, reconnect and live tail all
use the same code path. Every event carries `id: <seq>`, so a client can resume
with `Last-Event-ID` or `?after_seq=`. Heartbeats are SSE comments and never
enter the business event log.
"""
from __future__ import annotations

import json
import time
from typing import Any, AsyncIterator, Callable

from ..config import Settings


def normalize_event(event: dict[str, Any]) -> dict[str, Any]:
    """One event in the shape the API contract declares.

    A repository row names the payload `payload` and the timestamp `time`; the
    contract (and the console) reads `data` and `timestamp`. Both names are
    accepted on the way in and the frame always carries the contract names, so
    the REST page and the live stream cannot disagree about where the payload
    is.
    """
    data = event.get("data")
    if data is None:
        data = event.get("payload")
    return {
        "seq": event.get("seq"),
        "event_type": str(event.get("event_type") or ""),
        "level": str(event.get("level") or "L1"),
        "timestamp": str(event.get("timestamp") or event.get("time") or ""),
        "correlation_id": event.get("correlation_id"),
        "call_state": event.get("call_state"),
        "data": data or {},
    }


def event_lines(event: dict[str, Any]) -> str:
    """One event as an SSE frame."""
    seq = event.get("seq")
    payload = json.dumps(normalize_event(event), ensure_ascii=False, default=str)
    return f"id: {seq}\nevent: run_event\ndata: {payload}\n\n"


def heartbeat() -> str:
    """A comment frame: it keeps the connection alive without being an event."""
    return ": heartbeat\n\n"


async def stream_events(
    settings: Settings,
    fetch: Callable[[int, int], list[dict[str, Any]]],
    after_seq: int,
    is_terminal: Callable[[], bool],
    poll_interval: float | None = None,
    heartbeat_interval: float | None = None,
    max_seconds: float | None = None,
) -> AsyncIterator[str]:
    """Yield events after `after_seq`, then follow the run until it ends."""
    interval = float(poll_interval if poll_interval is not None
                     else settings.console_setting("sse", "poll_interval_s", 0.5))
    beat = float(heartbeat_interval if heartbeat_interval is not None
                 else settings.console_setting("sse", "heartbeat_s", 15))
    limit = int(settings.console_setting("pagination", "max_page_size", 500))
    cursor = int(after_seq)
    started = time.monotonic()
    last_beat = started

    while True:
        events = fetch(cursor, limit)
        for event in events:
            cursor = max(cursor, int(event.get("seq", cursor)))
            yield event_lines(event)
        now = time.monotonic()
        if now - last_beat >= beat:
            last_beat = now
            yield heartbeat()
        if is_terminal() and not events:
            break
        if max_seconds is not None and now - started >= max_seconds:
            break
        await _sleep(interval)


async def _sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)
