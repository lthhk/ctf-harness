"""Runtime contract (design doc §7.4).

A Runtime owns the execution environment of one Run: it prepares the workspace,
executes one command at a time, reports its state, and closes everything it
started. The orchestrator only ever talks to this interface, so the backend
(local subprocess or Docker) is a deployment decision, not a loop decision.

LocalSubprocessRuntime is NOT a security boundary. DockerRuntime is the only
backend that isolates untrusted challenge code.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Protocol, runtime_checkable

from ..models.tool import ToolStatus


class RuntimeStatus(str, Enum):
    created = "created"
    prepared = "prepared"
    running = "running"
    closed = "closed"
    failed = "failed"


@dataclass
class ExecOutcome:
    status: ToolStatus
    exit_code: int | None
    stdout: bytes
    stderr: bytes
    duration_ms: int
    error: str = ""


@dataclass
class RuntimeInfo:
    backend: str
    status: RuntimeStatus
    workspace: str
    detail: str = ""
    isolation: str = "none"


@runtime_checkable
class Runtime(Protocol):
    backend_name: str
    isolation: str

    def prepare(self) -> RuntimeInfo:
        """Create the execution environment for this run."""
        ...

    def execute(self, argv: list[str], cwd: str, timeout_seconds: int,
                stdin_text: str | None) -> ExecOutcome:
        """Run one command inside the prepared environment."""
        ...

    def status(self) -> RuntimeStatus:
        """The current state of this runtime."""
        ...

    def close(self) -> None:
        """Reap everything this runtime started. Idempotent."""
        ...
