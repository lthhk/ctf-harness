"""SQLite connection with WAL, foreign keys and versioned migrations (design doc §9.2)."""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone
from importlib import resources
from pathlib import Path

MIGRATIONS = ("0001_init.sql", "0002_evaluation_slots.sql", "0003_run_candidates.sql",
                 "0004_ingest_scope.sql", "0005_task_snapshot.sql", "0006_validation_ref.sql",
                 "0007_writer_identity.sql", "0008_retired_run_status.sql")


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


# The statements of a migration file, read once: a migration never changes.
_STATEMENTS: dict[str, list[str]] = {}


def _statements(version: str) -> list[str]:
    """The single statements of a migration file.

    `sqlite3.complete_statement` knows where a statement ends, so a semicolon
    inside a string or inside a comment does not split the file in the wrong
    place. The file is read as text, never with `executescript`, which would
    commit the statements on its own.
    """
    cached = _STATEMENTS.get(version)
    if cached is not None:
        return cached
    sql = (resources.files(__package__) / "migrations" / version).read_text(encoding="utf-8")
    statements: list[str] = []
    parts: list[str] = []
    for char in sql:
        parts.append(char)
        if char != ";":
            continue
        candidate = "".join(parts)
        if sqlite3.complete_statement(candidate):
            statements.append(candidate)
            parts = []
    tail = "".join(parts)
    if tail.strip():
        statements.append(tail)
    _STATEMENTS[version] = statements
    return statements


def _apply(conn: sqlite3.Connection, version: str, statement: str) -> None:
    """Run one statement of a migration.

    A column that an interrupted migration already added is not an error: its
    marker was never written, so the migration runs again and keeps the column
    instead of blocking the upgrade for ever.
    """
    try:
        conn.execute(statement)
    except sqlite3.OperationalError as exc:
        expected_types = {"writer_boot_id": "TEXT", "writer_start_ticks": "INTEGER"}
        prefix = "duplicate column name: "
        reason = str(exc).lower()
        if version != "0007_writer_identity.sql" or not reason.startswith(prefix):
            raise
        column = reason[len(prefix):]
        expected = expected_types.get(column)
        if expected is None or not any(
            (row[1], row[2].upper(), row[3], row[4]) == (column, expected, 0, None)
            for row in conn.execute("PRAGMA table_info(runs)")
        ):
            raise


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._connections: list[sqlite3.Connection] = []
        self._connections_lock = threading.Lock()
        # One writer at a time: a second BEGIN on the same file would fail.
        self._tx_lock = threading.RLock()
        self._tx_state = threading.local()
        self.migrate()

    @property
    def conn(self) -> sqlite3.Connection:
        """The connection of the calling thread.

        SQLite does not allow two threads to use one connection object at the
        same time: the console serves requests from a thread pool while the
        run thread writes to the same file. Each thread therefore gets its own
        connection; WAL lets the readers read while a writer works, and the
        writers are serialized by the transaction lock.
        """
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(
                str(self.path), timeout=10.0, isolation_level=None, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=10000")
            conn.execute("PRAGMA synchronous=NORMAL")
            self._local.conn = conn
            with self._connections_lock:
                self._connections.append(conn)
        return conn

    def migrate(self) -> list[str]:
        """Apply the migrations that are missing.

        Migration statements and their markers are committed together.
        `BEGIN IMMEDIATE` takes the write
        lock before the applied versions are read, so two processes that open
        the same old file cannot run the same migration twice.
        """
        done: list[str] = []
        with self.transaction() as conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
            applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
            for version in MIGRATIONS:
                if version in applied:
                    continue
                for statement in _statements(version):
                    _apply(conn, version, statement)
                conn.execute("INSERT INTO schema_migrations VALUES (?, ?)", (version, utcnow()))
                applied.add(version)
                done.append(version)
        return done

    def transaction(self) -> sqlite3.Connection:
        """`with db.transaction() as conn:` commits on success, rolls back on error.

        Concurrent callers wait for the current transaction; a nested transaction
        on the same thread joins the outer one instead of starting a second one.
        """
        return _Transaction(self)

    def integrity_check(self) -> str:
        return str(self.conn.execute("PRAGMA integrity_check").fetchone()[0])

    def close(self) -> None:
        with self._tx_lock:
            with self._connections_lock:
                connections = list(self._connections)
                self._connections.clear()
            for conn in connections:
                try:
                    conn.close()
                except sqlite3.Error:  # noqa: BLE001 - closing twice is harmless
                    pass
            # The calling thread must not keep a reference to a closed connection.
            self._local.conn = None


class _Transaction:
    def __init__(self, db: "Database"):
        self.db = db
        self.joined = False

    def __enter__(self) -> sqlite3.Connection:
        self.db._tx_lock.acquire()
        depth = getattr(self.db._tx_state, "depth", 0)
        if depth:
            # Already inside a transaction on this thread: join it.
            self.joined = True
            self.db._tx_state.depth = depth + 1
            return self.db.conn
        self.db.conn.execute("BEGIN IMMEDIATE")
        self.db._tx_state.depth = 1
        return self.db.conn

    def __exit__(self, exc_type, exc, tb) -> bool:
        try:
            if self.joined:
                self.db._tx_state.depth -= 1
                return False
            self.db._tx_state.depth = 0
            if exc_type is None:
                self.db.conn.execute("COMMIT")
            else:
                self.db.conn.execute("ROLLBACK")
            return False
        finally:
            self.db._tx_lock.release()
