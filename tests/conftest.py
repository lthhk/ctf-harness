"""Shared pytest fixtures. Tests never write to the real data root or to legacy runs/."""
from __future__ import annotations

import socket
import sys
from pathlib import Path

import pytest

from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.adapters.local_dir import LocalChallengeAdapter

_TESTS_DIR = str(Path(__file__).resolve().parent)
if _TESTS_DIR not in sys.path:
    sys.path.insert(0, _TESTS_DIR)

from api_client import (  # noqa: E402  (the path is fixed just above)
    LocalTestClient, cross_thread_wakeup_available, run_sync_inline)

if not cross_thread_wakeup_available():
    # This environment forbids the socket write that the event loop uses to
    # wake itself up from another thread.  asyncio drops the failing wake-up
    # silently, so every hop through a worker thread blocks forever and the
    # stock test client hangs before its first request.  Run the worker pool
    # inline and drive the application in the caller's own loop instead; the
    # application itself is untouched.
    import anyio.to_thread
    import fastapi.testclient

    anyio.to_thread.run_sync = run_sync_inline
    fastapi.testclient.TestClient = LocalTestClient


def tcp_sockets_available() -> bool:
    """Whether this environment lets a process open a TCP socket."""
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        return False
    probe.close()
    return True


@pytest.fixture(scope="session", autouse=True)
def _tcp_sockets():
    """Report the tests that need a TCP socket as skipped where there is none.

    A sandbox may deny ``socket(AF_INET, ...)`` outright.  A test that opens a
    local HTTP server cannot run there at all, so it is reported as skipped
    with the reason rather than as a failure of the code under test.  Outside
    such a sandbox nothing changes.
    """
    if tcp_sockets_available():
        yield
        return
    original = socket.socket.__init__

    def guarded(self, family=-1, type=-1, proto=-1, fileno=None):
        if family in (socket.AF_INET, socket.AF_INET6):
            # A skip exception is not an `Exception`, so the code under test
            # cannot mistake it for a failed connection.
            raise pytest.skip.Exception("this sandbox forbids TCP sockets")
        return original(self, family, type, proto, fileno)

    socket.socket.__init__ = guarded
    try:
        yield
    finally:
        socket.socket.__init__ = original


@pytest.fixture(autouse=True)
def isolated_home(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("CTF_HARNESS_HOME", str(home))
    legacy_runs = PROJECT_ROOT / "runs"
    data_root = PROJECT_ROOT / "var"
    before = set(p.name for p in legacy_runs.iterdir()) if legacy_runs.exists() else set()
    # The project data root may already hold real run records; tests must not add to it.
    var_before = set(p.name for p in data_root.iterdir()) if data_root.exists() else set()
    yield home
    after = set(p.name for p in legacy_runs.iterdir()) if legacy_runs.exists() else set()
    assert after - before == set(), f"test wrote into legacy runs/: {sorted(after - before)}"
    var_after = set(p.name for p in data_root.iterdir()) if data_root.exists() else set()
    assert var_after - var_before == set(), \
        f"test wrote into the project data root var/: {sorted(var_after - var_before)}"


@pytest.fixture(scope="session", autouse=True)
def _demo_validator_secrets():
    """Materialise the gitignored demo validator digests on a fresh checkout.

    ``validators/*.flag.json`` is intentionally not committed: the demo
    challenges live in the repo, their salted digests are local.  Regenerating
    them here keeps ``pytest`` self-contained without shipping answers.
    """
    root = str(PROJECT_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)
    from scripts.build_protocol_fixtures import ensure_secrets

    ensure_secrets()


@pytest.fixture
def settings() -> Settings:
    return Settings.load()


@pytest.fixture
def smoke_dir() -> Path:
    return PROJECT_ROOT / "challs" / "rsa-basic"


@pytest.fixture
def loaded_smoke(smoke_dir):
    return LocalChallengeAdapter().load(smoke_dir)


@pytest.fixture
def mock_script_path() -> Path:
    return PROJECT_ROOT / "tests" / "fixtures" / "mock_rsa_sequence.jsonl"
