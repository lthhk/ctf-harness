"""
LocalSubprocessRuntime: execute model-generated commands as local subprocesses.

SECURITY WARNING: this is NOT a security boundary. Model code runs with the same
user privileges as the harness. It applies engineering constraints only:
cwd confinement, resource limits, timeout+process-group kill, env scrubbing.
Real isolation requires sandbox/docker_runtime.py with Docker.
"""
from __future__ import annotations

import os
import resource
import signal
import subprocess
from pathlib import Path

from ..models.tool import ToolStatus
from .base import ExecOutcome, RuntimeInfo, RuntimeStatus


#: The only variables a child inherits. Anything else in the operator's
#: environment - API keys, tokens, SSH sockets - stays out of reach, which is
#: what actually protects the secrets: a blacklist over six keys is a no-op.
#: PYTHONPATH is deliberately not inherited: it can point at the project root
#: and the validators directory, and a script has no business importing them.
_ENV_ALLOWLIST = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")


def _build_env(secret_names: list[str], workspace_root: Path) -> dict[str, str]:
    """The minimal environment a sandboxed child gets."""
    env = {key: os.environ[key] for key in _ENV_ALLOWLIST if key in os.environ}
    # A configured secret name that happens to be one of the allow-listed keys
    # is still dropped; the allowlist is what does the protecting, not this.
    lower_blacklist = {s.lower() for s in secret_names}
    env = {k: v for k, v in env.items() if k.lower() not in lower_blacklist}
    env["CTF_HARNESS_WORKSPACE"] = str(workspace_root)
    return env


def _limits(cpu: int, memory_mb: int, pids: int, fsize_mb: int = 64):
    def apply():
        # Each limit is best-effort: some platforms (e.g. macOS) reject certain
        # rlimits (RLIMIT_NPROC/RLIMIT_AS) or disallow raising the hard limit.
        # A failure in preexec_fn aborts the child, so swallow individual errors.
        specs = [
            (getattr(resource, "RLIMIT_CPU", None), (cpu, cpu)),
            (getattr(resource, "RLIMIT_AS", None), (memory_mb * 1024 * 1024,) * 2),
            # RLIMIT_NPROC counts every process of the real user, not just
            # this child: on a busy host a small value is already below the
            # running count, and the child then cannot even start a thread.
            (getattr(resource, "RLIMIT_NPROC", None), (max(pids, 4096),) * 2),
            (getattr(resource, "RLIMIT_FSIZE", None), (fsize_mb * 1024 * 1024,) * 2),
            (getattr(resource, "RLIMIT_CORE", None), (0, 0)),
        ]
        for rlim, value in specs:
            if rlim is None:
                continue
            try:
                resource.setrlimit(rlim, value)
            except (ValueError, OSError):
                pass
    return apply


class LocalSubprocessRuntime:
    def __init__(
        self,
        workspace_root: Path,
        secret_names: list[str],
        cpu: int = 1,
        memory_mb: int = 2048,
        pids_limit: int = 128,
    ):
        self.workspace_root = workspace_root.resolve()
        self.secret_names = secret_names
        self.cpu = cpu
        self.memory_mb = memory_mb
        self.pids_limit = pids_limit
        self.backend_name = "local-subprocess"
        # Not a security boundary: the child runs with the harness user's privileges.
        self.isolation = "none"
        self._status = RuntimeStatus.created
        self._process_groups: set[int] = set()

    def prepare(self) -> RuntimeInfo:
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        self._status = RuntimeStatus.prepared
        return RuntimeInfo(
            backend=self.backend_name, status=self._status,
            workspace=str(self.workspace_root), isolation=self.isolation,
            detail="local subprocess; not a security boundary")

    def status(self) -> RuntimeStatus:
        return self._status

    def close(self) -> None:
        """Kill every process group this runtime started."""
        for pgid in list(self._process_groups):
            try:
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        self._process_groups.clear()
        self._status = RuntimeStatus.closed

    def execute(
        self,
        argv: list[str],
        cwd: str = ".",
        timeout_seconds: int = 30,
        stdin_text: str | None = None,
    ) -> ExecOutcome:
        return self.run(argv, cwd, timeout_seconds, stdin_text)

    def run(
        self,
        argv: list[str],
        cwd: str = ".",
        timeout_seconds: int = 30,
        stdin_text: str | None = None,
    ) -> ExecOutcome:
        rcwd = (self.workspace_root / cwd).resolve()
        try:
            rcwd.relative_to(self.workspace_root)
        except ValueError:
            return ExecOutcome(ToolStatus.policy_denied, None, b"", b"cwd escapes workspace", 0,
                               "cwd escapes workspace")

        # A model that names a directory the workspace does not have (it
        # writes "scripts/x.py" and then runs it with cwd="workspace") meant
        # the workspace itself.  Run it there and say so.
        cwd_note = ""
        if not rcwd.is_dir():
            rcwd = self.workspace_root
            cwd_note = "[harness] cwd 不存在，已改用工作区根目录\n"

        env = _build_env(self.secret_names, self.workspace_root)
        import time
        start = time.monotonic()
        try:
            proc = subprocess.Popen(
                argv,
                cwd=str(rcwd),
                env=env,
                stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                start_new_session=True,
                preexec_fn=_limits(self.cpu, self.memory_mb, self.pids_limit),
            )
            try:
                pgid = os.getpgid(proc.pid)
                self._process_groups.add(pgid)
            except (ProcessLookupError, PermissionError):
                pgid = None
            self._status = RuntimeStatus.running
            try:
                stdout, stderr = proc.communicate(
                    input=stdin_text.encode("utf-8") if stdin_text is not None else None,
                    timeout=timeout_seconds,
                )
                if pgid is not None:
                    self._process_groups.discard(pgid)
                status = ToolStatus.ok if proc.returncode == 0 else ToolStatus.execution_error
                if cwd_note:
                    stdout = cwd_note.encode("utf-8") + stdout
                return ExecOutcome(status, proc.returncode, stdout, stderr,
                                   int((time.monotonic() - start) * 1000))
            except subprocess.TimeoutExpired:
                # Kill the whole process group so children die too.
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    proc.kill()
                stdout, stderr = proc.communicate()
                if pgid is not None:
                    self._process_groups.discard(pgid)
                return ExecOutcome(
                    ToolStatus.timeout, None,
                    stdout + b"\n[harness] timeout: process group killed",
                    stderr, int((time.monotonic() - start) * 1000),
                    "execution timeout",
                )
        except (OSError, ValueError) as exc:
            return ExecOutcome(ToolStatus.execution_error, None, b"",
                               str(exc).encode("utf-8"),
                               int((time.monotonic() - start) * 1000), str(exc))
