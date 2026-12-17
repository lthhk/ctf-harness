"""P1 integration: PTY persistent sessions (design doc §12.2)."""
import pytest

from ctf_harness.tools.session import SessionManager


@pytest.mark.p1
def test_pty_session_multiturn(tmp_path):
    mgr = SessionManager("R-test", tmp_path)
    sid = mgr.open(["python3", "-i"])
    assert mgr.is_active(sid)
    assert mgr.write(sid, "print(6*7)\n")
    out = b""
    for _ in range(20):
        chunk = mgr.read(sid, wait_ms=200, max_bytes=4096) or b""
        out += chunk
        if b"42" in out:
            break
    assert b"42" in out
    assert mgr.close(sid)
    assert not mgr.is_active(sid)


@pytest.mark.p1
def test_session_bound_to_run(tmp_path):
    mgr1 = SessionManager("R-1", tmp_path)
    mgr2 = SessionManager("R-2", tmp_path)
    sid = mgr1.open(["python3", "-i"])
    assert mgr2._get(sid) is None  # cannot cross runs
    mgr1.close_all()
