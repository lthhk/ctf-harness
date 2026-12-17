"""
DockerRuntime: real isolation for untrusted challenge code (design doc §7.4).

The container is started through the docker CLI with a fixed, restrictive set of
flags. Nothing about the container is derived from model output: the image comes
from the RuntimeProfile, the mounts are the Run workspace only, and the command
is argv (never a shell string).

Guarantees enforced by the flags below:
  * no --privileged, no --cap-add, --cap-drop ALL
  * --security-opt no-new-privileges, default seccomp profile
  * non-root user (65534:65534), read-only root filesystem
  * --network none (offline) or an explicit internal network
  * CPU / memory / pids limits from the RuntimeProfile
  * only the Run workspace is mounted; the docker socket never is

Disabled by default (`executor.backend: local-subprocess` in policy.yaml).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

from ..models.tool import ToolStatus
from .base import ExecOutcome, RuntimeInfo, RuntimeStatus

DEFAULT_IMAGE = "python:3.12-slim"


class DockerRuntime:
    backend_name = "docker"
    isolation = "container"

    def __init__(
        self,
        workspace_root: Path,
        secret_names: list[str],
        cpu: int = 1,
        memory_mb: int = 2048,
        pids_limit: int = 128,
        image: str = DEFAULT_IMAGE,
        network: str = "none",
        binary: str = "docker",
    ):
        self.workspace_root = workspace_root.resolve()
        self.secret_names = secret_names
        self.cpu = cpu
        self.memory_mb = memory_mb
        self.pids_limit = pids_limit
        self.image = image
        self.network = network
        self.binary = binary
        self._status = RuntimeStatus.created
        self._containers: set[str] = set()

    # ---------- lifecycle ----------
    def prepare(self) -> RuntimeInfo:
        self.workspace_root.mkdir(parents=True, exist_ok=True)
        if shutil.which(self.binary) is None:
            self._status = RuntimeStatus.failed
            raise RuntimeError(f"docker binary {self.binary!r} is not available")
        self._status = RuntimeStatus.prepared
        return RuntimeInfo(
            backend=self.backend_name, status=self._status,
            workspace=str(self.workspace_root), isolation=self.isolation,
            detail=f"image={self.image} network={self.network}")

    def status(self) -> RuntimeStatus:
        return self._status

    def close(self) -> None:
        """Remove every container this runtime started."""
        for name in list(self._containers):
            subprocess.run([self.binary, "rm", "-f", name],
                           capture_output=True, timeout=30, check=False)
        self._containers.clear()
        self._status = RuntimeStatus.closed

    # ---------- execution ----------
    def execute(self, argv: list[str], cwd: str = ".", timeout_seconds: int = 30,
                stdin_text: str | None = None) -> ExecOutcome:
        rcwd = (self.workspace_root / cwd).resolve()
        try:
            rcwd.relative_to(self.workspace_root)
        except ValueError:
            return ExecOutcome(ToolStatus.policy_denied, None, b"", b"cwd escapes workspace", 0,
                               "cwd escapes workspace")
        if self._status is not RuntimeStatus.prepared:
            return ExecOutcome(ToolStatus.session_lost, None, b"", b"runtime not prepared", 0,
                               "runtime not prepared")

        name = f"ctf-harness-{os.getpid()}-{int(time.time() * 1000)}"
        cmd = self._run_command(name, argv, rcwd)
        start = time.monotonic()
        try:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False,
            )
            self._containers.add(name)
            try:
                stdout, stderr = proc.communicate(
                    input=stdin_text.encode("utf-8") if stdin_text is not None else None,
                    timeout=timeout_seconds,
                )
                status = ToolStatus.ok if proc.returncode == 0 else ToolStatus.execution_error
                return ExecOutcome(status, proc.returncode, stdout, stderr,
                                   int((time.monotonic() - start) * 1000))
            except subprocess.TimeoutExpired:
                proc.kill()
                stdout, stderr = proc.communicate()
                return ExecOutcome(ToolStatus.timeout, None,
                                   stdout + b"\n[harness] timeout: container killed", stderr,
                                   int((time.monotonic() - start) * 1000), "execution timeout")
        except (OSError, ValueError) as exc:
            return ExecOutcome(ToolStatus.execution_error, None, b"", str(exc).encode("utf-8"),
                               int((time.monotonic() - start) * 1000), str(exc))
        finally:
            subprocess.run([self.binary, "rm", "-f", name], capture_output=True, timeout=30,
                           check=False)
            self._containers.discard(name)

    def _run_command(self, name: str, argv: list[str], cwd: Path) -> list[str]:
        """The docker command for one execution.

        The whole workspace is mounted and the workdir is the requested
        subdirectory inside it, which is what the local backend does: the process
        starts in `cwd` and `..` still reaches the workspace root. Mounting `cwd`
        itself made `cwd="scripts"` hide the rest of the workspace and turn
        `../out.txt` into a write outside the mount, so the same model action
        behaved differently depending on the backend.
        """
        try:
            relative = cwd.resolve().relative_to(self.workspace_root.resolve())
        except ValueError:
            relative = Path(".")
        workdir = "/workspace" if str(relative) in (".", "") else f"/workspace/{relative}"
        return [
            self.binary, "run", "--rm", "--name", name,
            "--network", self.network,
            "--read-only",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--user", "65534:65534",
            "--cpus", str(self.cpu),
            "--memory", f"{self.memory_mb}m",
            "--pids-limit", str(self.pids_limit),
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
            "--workdir", workdir,
            "--volume", f"{self.workspace_root}:/workspace:rw",
            self.image,
            *argv,
        ]
