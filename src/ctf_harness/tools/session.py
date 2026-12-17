"""PTY persistent interactive sessions for GDB/TCP tools (design doc §4.3.3).

Sessions are bound to a run_id, have idle timeout + max lifetime, and are all
closed when the run ends. Output is captured and the model only sees bounded summaries.
"""
from __future__ import annotations

import os
import pty
import select
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Settings
from ..sandbox.local_runtime import _build_env


class PathEscapeError(ValueError):
    """The requested cwd is outside the run's workspace."""


@dataclass
class Session:
    session_id: str
    run_id: str
    master_fd: int
    proc: subprocess.Popen
    created_at: float = field(default_factory=time.time)
    last_used: float = field(default_factory=time.time)
    max_lifetime_s: int = 600
    idle_timeout_s: int = 120
    buffer: bytes = b""
    alive: bool = True

    def is_expired(self) -> bool:
        now = time.time()
        return (now - self.created_at > self.max_lifetime_s) or (now - self.last_used > self.idle_timeout_s)


class SessionManager:
    def __init__(self, run_id: str, workspace_root: Path, settings: Settings | None = None):
        self.run_id = run_id
        self.workspace_root = workspace_root.resolve()
        self.settings = settings or Settings.load()
        self._sessions: dict[str, Session] = {}
        self._counter = 0

    def open(self, argv: list[str], cwd: str = ".", timeout_seconds: int | None = None) -> str:
        rcwd = (self.workspace_root / cwd).resolve()
        try:
            rcwd.relative_to(self.workspace_root)
        except ValueError as exc:
            # A cwd outside the workspace is a refusal, not a crash: the caller
            # turns this into a policy_denied tool result.
            raise PathEscapeError(f"cwd escapes workspace: {cwd!r}") from exc
        master_fd, slave_fd = pty.openpty()
        # The same minimal environment `sandbox.exec` gives a script: a session
        # shell runs the model's code too, so it must not be more trusted than
        # the sandbox. A blacklist of five names used to leave everything else
        # in the operator's environment (GITHUB_TOKEN, HF_TOKEN, SSH_AUTH_SOCK…)
        # readable by the model.
        env = _build_env(self.settings.env_secret_names(), self.workspace_root)
        env.setdefault("TERM", "dumb")
        proc = subprocess.Popen(
            argv, cwd=str(rcwd), env=env,
            stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
            start_new_session=True, close_fds=True,
        )
        os.close(slave_fd)
        self._counter += 1
        sid = f"S-{self.run_id}-{self._counter:03d}"
        session = Session(session_id=sid, run_id=self.run_id, master_fd=master_fd, proc=proc)
        if timeout_seconds is not None:
            # The tool schema declares timeout_seconds; honouring it here is what
            # makes the declaration true.
            session.max_lifetime_s = int(timeout_seconds)
            session.idle_timeout_s = min(session.idle_timeout_s, int(timeout_seconds))
        self._sessions[sid] = session
        return sid

    def _get(self, session_id: str) -> Session | None:
        s = self._sessions.get(session_id)
        if s is None or s.run_id != self.run_id:
            return None
        return s

    def write(self, session_id: str, data: str) -> bool:
        s = self._get(session_id)
        if s is None or not s.alive or s.is_expired():
            return False
        try:
            os.write(s.master_fd, data.encode("utf-8"))
            s.last_used = time.time()
            return True
        except OSError:
            s.alive = False
            return False

    def read(self, session_id: str, wait_ms: int = 500, max_bytes: int = 8192) -> bytes | None:
        s = self._get(session_id)
        if s is None:
            return None
        deadline = time.time() + wait_ms / 1000.0
        collected = b""
        while time.time() < deadline and len(collected) < max_bytes:
            readable, _, _ = select.select([s.master_fd], [], [], 0.1)
            if readable:
                try:
                    chunk = os.read(s.master_fd, min(4096, max_bytes - len(collected)))
                except OSError:
                    s.alive = False
                    break
                if not chunk:
                    s.alive = False
                    break
                collected += chunk
            if s.proc.poll() is not None and not readable:
                break
        s.last_used = time.time()
        s.buffer += collected
        return collected

    def close(self, session_id: str) -> bool:
        s = self._get(session_id)
        if s is None:
            return False
        self._teardown(s)
        self._sessions.pop(session_id, None)
        return True

    def close_all(self) -> None:
        for sid in list(self._sessions):
            self.close(sid)

    def alive_sessions(self) -> list[str]:
        alive = []
        for sid, s in self._sessions.items():
            if s.proc.poll() is not None:
                s.alive = False
            if s.alive and not s.is_expired():
                alive.append(sid)
        return alive

    def is_active(self, session_id: str) -> bool:
        s = self._get(session_id)
        if s is None:
            return False
        if s.proc.poll() is not None:
            s.alive = False
        return s.alive and not s.is_expired()

    def _teardown(self, s: Session) -> None:
        try:
            if s.proc.poll() is None:
                s.proc.terminate()
                try:
                    s.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    s.proc.kill()
        finally:
            try:
                os.close(s.master_fd)
            except OSError:
                pass
            s.alive = False
