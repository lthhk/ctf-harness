"""Shared quota coordination for model requests.

Rate limits are a property of the provider account, not of one process. The
coordinator therefore lives in one SQLite file that every CLI process opens, and
it holds the scopes (requests per minute, tokens per minute, concurrency,
cooldown) plus the reservations of requests that were admitted but not settled.

Network calls never happen while a write transaction is open.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

WINDOW_SECONDS = 60.0
DEFAULT_DB = Path.home() / ".cache" / "ctf-harness" / "quota.sqlite3"


def account_alias(api_key: str) -> str:
    """A stable, non-reversible label for the account; the key never leaves here."""
    if not api_key:
        return "anonymous"
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:12]


def scope_key(base_url: str, api_key: str, quota_group: str = "default") -> str:
    host = ""
    if base_url:
        host = base_url.split("//", 1)[-1].split("/", 1)[0]
    return f"{host or 'unknown'}:{account_alias(api_key)}:{quota_group or 'default'}"


@dataclass
class QuotaLease:
    request_id: str
    scope: str
    reserved_tokens: int
    window_tokens: int
    dispatched_at: float


@dataclass
class QuotaScopeConfig:
    rpm: int | None = None
    tpm: int | None = None
    max_concurrency: int | None = None
    # How long a rate limit pauses the scope when the provider gives no hint.
    cooldown_s: float = 30.0
    # How long a dispatched request may hold the concurrency slot. A run that
    # dies mid-request leaves its lease behind; the lease has to expire for the
    # account to be usable again, so it must not outlast the request by much.
    lease_ttl_s: float = 240.0

    @classmethod
    def from_env(cls) -> "QuotaScopeConfig":
        def _int(name: str) -> int | None:
            raw = os.environ.get(name)
            try:
                return int(raw) if raw not in (None, "") else None
            except ValueError:
                return None

        def _float(name: str, default: float) -> float:
            raw = os.environ.get(name)
            try:
                return float(raw) if raw not in (None, "") else default
            except ValueError:
                return default

        return cls(rpm=_int("CTF_QUOTA_RPM"), tpm=_int("CTF_QUOTA_TPM"),
                   max_concurrency=_int("CTF_QUOTA_CONCURRENCY"),
                   cooldown_s=_float("CTF_QUOTA_COOLDOWN_S", 30.0),
                   lease_ttl_s=_float("CTF_QUOTA_LEASE_TTL_S", 240.0))


class SharedQuota:
    """One SQLite file, many processes: the account's limits are respected."""

    def __init__(self, db_path: Path | None = None, scope: str = "default",
                 config: QuotaScopeConfig | None = None):
        self.db_path = Path(db_path or os.environ.get("CTF_QUOTA_DB") or DEFAULT_DB)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.scope = scope
        self.config = config or QuotaScopeConfig.from_env()
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), timeout=15, isolation_level=None)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._create_schema()

    def _create_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS quota_scopes (
                scope TEXT PRIMARY KEY,
                rpm INTEGER, tpm INTEGER, max_concurrency INTEGER,
                window_start REAL, window_count INTEGER, window_tokens INTEGER,
                concurrency INTEGER, cooldown_until REAL, updated_at REAL
            );
            CREATE TABLE IF NOT EXISTS request_reservations (
                request_id TEXT PRIMARY KEY,
                scope TEXT, run_id TEXT, reserved_tokens INTEGER, window_tokens INTEGER,
                dispatched_at REAL, lease_expires_at REAL, status TEXT,
                settlement_source TEXT, created_at REAL, released INTEGER DEFAULT 0
            );
            """
        )

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:  # noqa: BLE001
            pass

    # --- scope state ---
    def _scope_row(self, scope: str) -> sqlite3.Row:
        self._conn.execute(
            "INSERT OR IGNORE INTO quota_scopes(scope, window_start, window_count, window_tokens, "
            "concurrency, cooldown_until, updated_at) VALUES(?,?,0,0,0,0,?)",
            (scope, time.time(), time.time()),
        )
        self._conn.row_factory = sqlite3.Row
        return self._conn.execute("SELECT * FROM quota_scopes WHERE scope=?", (scope,)).fetchone()

    def _write_scope(self, scope: str, **values: Any) -> None:
        if not values:
            return
        columns = ", ".join(f"{key}=?" for key in values)
        self._conn.execute(f"UPDATE quota_scopes SET {columns} WHERE scope=?",
                           (*values.values(), scope))

    def _reclaim(self, scope: str) -> None:
        """Expired leases free their slot; the remote request may still be running.

        Reclaiming a slot is not a cancellation: the fact that the request went
        out stays in the reservation row.
        """
        now = time.time()
        self._conn.execute(
            "UPDATE request_reservations SET status='expired' "
            "WHERE scope=? AND status='dispatched' AND lease_expires_at IS NOT NULL "
            "AND lease_expires_at < ?", (scope, now))
        released = self._conn.execute(
            "SELECT COUNT(*) FROM request_reservations WHERE scope=? AND status='expired' "
            "AND released=0", (scope,)).fetchone()[0]
        if released:
            self._conn.execute(
                "UPDATE request_reservations SET status='expired', released=1 "
                "WHERE scope=? AND status='expired' AND released=0", (scope,))
            self._conn.execute(
                "UPDATE quota_scopes SET concurrency=MAX(0, concurrency-?) WHERE scope=?",
                (released, scope))

    # --- admission ---
    def wait_for_capacity(self, *, request_id: str, run_id: str, estimated_tokens: int,
                          timeout_s: float = 300.0,
                          cancelled: Callable[[], bool] | None = None) -> QuotaLease | None:
        """Block until the scope allows one more request. None means cancelled."""
        deadline = time.monotonic() + timeout_s
        window_tokens = estimated_tokens
        while True:
            if cancelled is not None and cancelled():
                return None
            with self._lock:
                # `isolation_level=None` means autocommit: without an explicit
                # transaction two processes both read the same counters and the
                # second write silently overwrites the first, so the scope hands
                # out more concurrency than it has. BEGIN IMMEDIATE takes the
                # write lock before the read.
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    lease, wait_for = self._try_reserve(request_id, run_id, estimated_tokens,
                                                        window_tokens, now=time.time())
                except Exception:
                    self._conn.execute("ROLLBACK")
                    raise
                self._conn.execute("COMMIT")
                if lease is not None:
                    return lease
            if time.monotonic() >= deadline:
                # None means "no slot in time"; the caller tells a cancellation
                # from a timeout, the two are not the same fact.
                return None
            time.sleep(min(max(wait_for, 0.2), 5.0))

    def _try_reserve(self, request_id: str, run_id: str, estimated_tokens: int,
                     window_tokens: int, now: float) -> tuple[QuotaLease | None, float]:
        """One attempt inside the caller's transaction.

        Returns the lease, or None plus how long to wait before trying again.
        """
        row = self._scope_row(self.scope)
        self._reclaim(self.scope)
        row = self._scope_row(self.scope)
        window_start = float(row["window_start"] or 0)
        if now - window_start >= WINDOW_SECONDS:
            window_start = now
            self._write_scope(self.scope, window_start=window_start, window_count=0,
                              window_tokens=0)
            row = self._scope_row(self.scope)
        cooldown_until = float(row["cooldown_until"] or 0)
        if cooldown_until > now:
            return None, cooldown_until - now
        rpm = self.config.rpm if self.config.rpm is not None else row["rpm"]
        tpm = self.config.tpm if self.config.tpm is not None else row["tpm"]
        max_conc = (self.config.max_concurrency if self.config.max_concurrency is not None
                    else row["max_concurrency"])
        if rpm is not None and int(row["window_count"] or 0) + 1 > int(rpm):
            return None, max(0.5, window_start + WINDOW_SECONDS - now)
        if tpm is not None and int(row["window_tokens"] or 0) + window_tokens > int(tpm):
            return None, max(0.5, window_start + WINDOW_SECONDS - now)
        if max_conc is not None and int(row["concurrency"] or 0) + 1 > int(max_conc):
            return None, 1.0
        self._write_scope(self.scope,
                          window_start=window_start,
                          window_count=int(row["window_count"] or 0) + 1,
                          window_tokens=int(row["window_tokens"] or 0) + window_tokens,
                          concurrency=int(row["concurrency"] or 0) + 1,
                          updated_at=now)
        self._conn.execute(
            "INSERT OR REPLACE INTO request_reservations(request_id, scope, run_id, "
            "reserved_tokens, window_tokens, dispatched_at, lease_expires_at, status, "
            "settlement_source, created_at, released) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
            (request_id, self.scope, run_id, estimated_tokens, window_tokens, now,
             now + float(self.config.lease_ttl_s), "dispatched", None, now))
        return (QuotaLease(request_id=request_id, scope=self.scope,
                           reserved_tokens=estimated_tokens, window_tokens=window_tokens,
                           dispatched_at=now), 0.0)

    def settle(self, lease: QuotaLease | None, *, reported_tokens: int | None = None,
               window_tokens: int | None = None) -> None:
        """Settle a reservation once; the window keeps the reservation's size."""
        if lease is None:
            return
        with self._lock:
            row = self._conn.execute(
                "SELECT status, released FROM request_reservations WHERE request_id=?",
                (lease.request_id,)).fetchone()
            if row is None:
                return
            status, released = row[0], row[1]
            if status == "settled":
                return
            source = "reported" if reported_tokens is not None else "unknown"
            # The window keeps the reserved size: a provider that limits by the
            # largest request must not get the difference back.
            keep = window_tokens if window_tokens is not None else lease.window_tokens
            self._conn.execute(
                "UPDATE request_reservations SET status='settled', settlement_source=?, "
                "released=1 WHERE request_id=?", (source, lease.request_id))
            if not released:
                self._conn.execute(
                    "UPDATE quota_scopes SET concurrency=MAX(0, concurrency-1), updated_at=? "
                    "WHERE scope=?", (time.time(), self.scope))

    def note_rate_limited(self, retry_after_s: float | None = None) -> float:
        """A 429 becomes a shared cooldown; every run of this account waits."""
        delay = float(retry_after_s) if retry_after_s else float(self.config.cooldown_s)
        with self._lock:
            row = self._scope_row(self.scope)
            until = max(float(row["cooldown_until"] or 0), time.time() + delay)
            self._write_scope(self.scope, cooldown_until=until, updated_at=time.time())
        return delay

    def cooldown_remaining(self) -> float:
        row = self._scope_row(self.scope)
        return max(0.0, float(row["cooldown_until"] or 0) - time.time())

    def snapshot(self) -> dict[str, Any]:
        row = self._scope_row(self.scope)
        return {
            "scope": self.scope,
            "window_count": int(row["window_count"] or 0),
            "window_tokens": int(row["window_tokens"] or 0),
            "concurrency": int(row["concurrency"] or 0),
            "cooldown_remaining_s": round(self.cooldown_remaining(), 2),
        }
