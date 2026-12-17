"""The console serves requests from a thread pool; the store must survive it.

The API handler runs in a worker thread while the run thread writes to the
same database. SQLite does not allow two threads to use one connection object
at the same time, so the database hands out one connection per thread.
"""
from __future__ import annotations

import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ctf_harness.api.app import create_app
from ctf_harness.config import Settings
from ctf_harness.storage.database import Database


@pytest.fixture()
def client(tmp_path: Path):
    settings = Settings.load()
    settings.home = tmp_path / "home"
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def test_the_database_hands_out_one_connection_per_thread(tmp_path: Path):
    db = Database(tmp_path / "harness.sqlite3")
    try:
        connections: list[object] = []
        errors: list[BaseException] = []

        def reader() -> None:
            try:
                for _ in range(50):
                    connections.append(db.conn)
                    db.conn.execute("SELECT 1").fetchone()
                    db.conn.execute("SELECT count(*) FROM schema_migrations").fetchone()
            except BaseException as exc:  # noqa: BLE001 - the failure is the result
                errors.append(exc)

        threads = [threading.Thread(target=reader) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert not errors, errors
        # Four threads, four connections: the same one would be shared wrongly.
        assert len({id(conn) for conn in connections}) == 4
    finally:
        db.close()


def test_concurrent_reads_of_the_console_do_not_fail(client: TestClient):
    """The status endpoint scans every run; it must not break under load."""
    errors: list[str] = []

    def call() -> None:
        for _ in range(10):
            response = client.get("/api/v1/settings/status")
            if response.status_code != 200:
                errors.append(f"{response.status_code}: {response.text[:120]}")

    threads = [threading.Thread(target=call) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors, errors


def test_a_read_during_a_write_does_not_fail(client: TestClient):
    """The run thread writes while the API thread reads."""
    from ctf_harness.config import PROJECT_ROOT

    service = client.app.state.service
    task = service.register_task(PROJECT_ROOT / "challs" / "proto-gcd")
    errors: list[str] = []

    def writer() -> None:
        try:
            service.create_run(task["task_id"], mock=True)
        except Exception as exc:  # noqa: BLE001 - the failure is the result
            errors.append(f"write: {exc}")

    def reader() -> None:
        for _ in range(20):
            response = client.get("/api/v1/runs?limit=5")
            if response.status_code != 200:
                errors.append(f"read: {response.status_code}")

    threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors, errors
