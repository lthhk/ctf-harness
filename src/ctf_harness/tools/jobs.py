"""Background jobs for work that outlives one turn.

`sandbox.exec` is synchronous and capped, so a script that talks to the target
for twenty minutes cannot finish: it is killed, and the model has to start over.
A job is the same subprocess with its output on disk, so the model can poll it,
read the output from an offset and kill it - and the run cleans up whatever is
left.
"""
from __future__ import annotations

import os
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..sandbox.local_runtime import _build_env


class PathEscapeError(ValueError):
    """A cwd outside the workspace: a refusal, not a relocated run."""


@dataclass
class Job:
    job_id: str
    argv: list[str]
    cwd: str
    started_at: float
    proc: subprocess.Popen
    stdout_path: Path
    stderr_path: Path
    max_lifetime_s: int = 3600
    exit_code: int | None = None
    killed: bool = False
    finished_at: float | None = None

    def state(self) -> str:
        if self.killed:
            return "killed"
        code = self.proc.poll()
        if code is None:
            return "running" if not self._expired() else "expired"
        self.exit_code = code
        if self.finished_at is None:
            self.finished_at = time.time()
        return "done" if code == 0 else "failed"

    def _expired(self) -> bool:
        return time.time() - self.started_at > self.max_lifetime_s

    def bytes_out(self) -> int:
        try:
            return self.stdout_path.stat().st_size
        except OSError:
            return 0

    def elapsed_s(self) -> float:
        end = self.finished_at if self.finished_at is not None else time.time()
        return round(end - self.started_at, 2)


class JobManager:
    """Every background job of one run."""

    def __init__(self, workspace_root: Path, secret_names: list[str] | None = None,
                 env: dict[str, str] | None = None):
        self.workspace_root = Path(workspace_root).resolve()
        # A background job must not be less isolated than a synchronous one: the
        # child gets the same minimal environment with the secrets stripped.
        # `env=None` used to reach Popen as None, which makes the child inherit
        # the harness's own environment - API keys included.
        self.env = env if env is not None else _build_env(list(secret_names or []),
                                                          self.workspace_root)
        self._jobs: dict[str, Job] = {}
        self._counter = 0
        (self.workspace_root / "temp").mkdir(parents=True, exist_ok=True)

    def spawn(self, argv: list[str], cwd: str = ".", max_lifetime_s: int = 3600) -> Job:
        rcwd = (self.workspace_root / cwd).resolve()
        try:
            rcwd.relative_to(self.workspace_root)
        except ValueError as exc:
            # Refuse, exactly like sandbox.exec and session.open do. Silently
            # running the job in the workspace root was the most permissive of
            # the three answers to the same request.
            raise PathEscapeError(f"cwd escapes workspace: {cwd!r}") from exc
        self._counter += 1
        job_id = f"JOB-{self._counter:03d}"
        out = self.workspace_root / "temp" / f"{job_id}.out"
        err = self.workspace_root / "temp" / f"{job_id}.err"
        with out.open("wb") as fh_out, err.open("wb") as fh_err:
            proc = subprocess.Popen(
                argv, cwd=str(rcwd), env=self.env,
                stdin=subprocess.DEVNULL, stdout=fh_out, stderr=fh_err,
                start_new_session=True,
            )
        job = Job(job_id=job_id, argv=list(argv), cwd=str(rcwd), started_at=time.time(),
                  proc=proc, stdout_path=out, stderr_path=err, max_lifetime_s=max_lifetime_s)
        self._jobs[job_id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        # Every access is a chance to enforce the lifetime: `max_lifetime_s` used
        # to only label the state, because nothing ever called reap().
        self.reap()
        return self._get(job_id)

    def _get(self, job_id: str) -> Job | None:
        """The job itself, without reaping: what reap() and kill() need."""
        return self._jobs.get(job_id)

    def read_output(self, job_id: str, offset: int = 0, limit: int = 8192) -> tuple[bytes, int]:
        job = self.get(job_id)
        if job is None:
            return b"", 0
        try:
            with job.stdout_path.open("rb") as fh:
                fh.seek(max(0, offset))
                data = fh.read(max(0, limit))
                return data, fh.tell()
        except OSError:
            return b"", 0

    def read_stderr(self, job_id: str, limit: int = 4096) -> bytes:
        job = self.get(job_id)
        if job is None:
            return b""
        try:
            return job.stderr_path.read_bytes()[-limit:]
        except OSError:
            return b""

    def kill(self, job_id: str) -> bool:
        job = self._get(job_id)
        if job is None or job.proc.poll() is not None:
            return False
        try:
            os.killpg(os.getpgid(job.proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                job.proc.kill()
            except OSError:
                pass
        job.killed = True
        job.finished_at = time.time()
        return True

    def reap(self) -> list[str]:
        """Kill whatever outran its lifetime; the run never leaves a process behind."""
        reaped: list[str] = []
        for job_id, job in list(self._jobs.items()):
            if job.proc.poll() is None and job._expired():
                self.kill(job_id)
                reaped.append(job_id)
        return reaped

    def close_all(self) -> None:
        for job_id in list(self._jobs):
            self.kill(job_id)

    def snapshot(self) -> list[dict[str, Any]]:
        self.reap()
        return [{
            "job_id": job.job_id, "state": job.state(), "exit_code": job.exit_code,
            "bytes_out": job.bytes_out(), "elapsed_s": job.elapsed_s(),
            "argv": job.argv,
        } for job in self._jobs.values()]
