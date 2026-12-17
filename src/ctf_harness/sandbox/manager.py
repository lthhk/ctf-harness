"""Sandbox manager: picks the execution backend and owns the run's environment.

The backend comes from `policy.yaml` (`executor.backend`), which only the
control side may change. Every state change is reported so the run can record
`runtime.status` events; nothing here decides what the model may do.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ..config import Settings
from ..models.tool import ToolStatus
from .base import ExecOutcome, RuntimeInfo, RuntimeStatus


class SandboxManager:
    def __init__(
        self,
        settings: Settings,
        workspace_root: Path,
        profile: str,
        on_status: Callable[[str, dict[str, Any]], None] | None = None,
    ):
        self.settings = settings
        self.workspace_root = workspace_root
        self.profile_name = profile
        self.on_status = on_status
        self.runtime = self._build_runtime()
        self.info: RuntimeInfo | None = None
        self._destroyed = False

    def _build_runtime(self):
        res = self.settings.profile(self.profile_name).get("resources", {})
        executor = self.settings.executor_config()
        backend = self.settings.executor_backend()
        common = dict(
            workspace_root=self.workspace_root,
            secret_names=self.settings.env_secret_names(),
            cpu=int(res.get("cpu", 1)),
            memory_mb=int(res.get("memory_mb", 2048)),
            pids_limit=int(res.get("pids_limit", 128)),
        )
        if backend == "docker":
            if not executor.get("docker_enabled"):
                raise RuntimeError(
                    "executor.backend=docker requires executor.docker_enabled=true in policy.yaml")
            from .docker_runtime import DockerRuntime

            return DockerRuntime(
                **common,
                image=str(executor.get("docker_image", "python:3.12-slim")),
                network=str(executor.get("docker_network", "none")),
            )
        from .local_runtime import LocalSubprocessRuntime

        return LocalSubprocessRuntime(**common)

    # ---------- lifecycle ----------
    def prepare(self) -> RuntimeInfo:
        """Create the environment for this run and report it."""
        self.info = self.runtime.prepare()
        self._emit("prepared", {
            "backend": self.info.backend, "isolation": self.info.isolation,
            "workspace": self.info.workspace, "detail": self.info.detail,
        })
        return self.info

    def status(self) -> RuntimeStatus:
        return self.runtime.status()

    def execute(self, argv: list[str], cwd: str, timeout: int, stdin: str | None) -> ExecOutcome:
        if self._destroyed:
            return ExecOutcome(ToolStatus.session_lost, None, b"", b"sandbox destroyed", 0)
        return self.runtime.execute(argv, cwd, timeout, stdin)

    def destroy(self) -> None:
        """Reap the environment; late calls fail clearly."""
        if self._destroyed:
            return
        self._destroyed = True
        try:
            self.runtime.close()
        finally:
            self._emit("closed", {"backend": self.runtime.backend_name})

    def _emit(self, status: str, data: dict[str, Any]) -> None:
        if self.on_status is None:
            return
        try:
            self.on_status(status, data)
        except Exception:  # noqa: BLE001 - status reporting never breaks the run
            pass
