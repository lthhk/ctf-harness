"""T15, T16: Runtime lifecycle and isolation (design doc §7.4).

The runtime backend is a deployment decision taken in policy.yaml. The tests
cover the contract (prepare / execute / status / close), the backend selection,
and - when Docker is available - the actual isolation flags.
"""
import shutil
import subprocess

import pytest

from ctf_harness.config import Settings
from ctf_harness.models.tool import ToolStatus
from ctf_harness.sandbox.base import RuntimeStatus
from ctf_harness.sandbox.docker_runtime import DockerRuntime
from ctf_harness.sandbox.local_runtime import LocalSubprocessRuntime
from ctf_harness.sandbox.manager import SandboxManager


# ---------- T15: the contract ----------
def test_local_runtime_follows_the_lifecycle(tmp_path):
    rt = LocalSubprocessRuntime(tmp_path, [])
    assert rt.status() == RuntimeStatus.created
    info = rt.prepare()
    assert info.backend == "local-subprocess" and info.status == RuntimeStatus.prepared
    assert info.isolation == "none", "the local backend is explicitly not a boundary"

    outcome = rt.execute(["echo", "hello"], ".", 10, None)
    assert outcome.status == ToolStatus.ok and outcome.stdout.strip() == b"hello"
    assert rt.status() == RuntimeStatus.running

    rt.close()
    assert rt.status() == RuntimeStatus.closed
    # Closing twice is safe.
    rt.close()


def test_local_runtime_kills_the_process_group_on_timeout(tmp_path):
    rt = LocalSubprocessRuntime(tmp_path, [])
    rt.prepare()
    outcome = rt.execute(["sleep", "30"], ".", 1, None)
    assert outcome.status == ToolStatus.timeout
    assert "process group killed" in outcome.stdout.decode("utf-8", "replace")
    rt.close()


def test_local_runtime_rejects_a_cwd_outside_the_workspace(tmp_path):
    rt = LocalSubprocessRuntime(tmp_path, [])
    rt.prepare()
    outcome = rt.execute(["echo", "x"], "../..", 5, None)
    assert outcome.status == ToolStatus.policy_denied
    assert "escapes workspace" in outcome.error


def test_manager_selects_the_backend_from_policy(tmp_path):
    settings = Settings.load()
    manager = SandboxManager(settings, tmp_path / "ws", "base")
    assert manager.runtime.backend_name == settings.executor_backend()
    assert settings.executor_backend() == "local-subprocess", "the default backend is unchanged"

    statuses: list[tuple[str, dict]] = []
    manager.on_status = lambda status, data: statuses.append((status, data))
    info = manager.prepare()
    assert info.status == RuntimeStatus.prepared
    assert statuses and statuses[0][0] == "prepared"
    assert statuses[0][1]["backend"] == "local-subprocess"

    manager.destroy()
    assert any(s == "closed" for s, _ in statuses)
    # A destroyed sandbox fails clearly instead of running anything.
    outcome = manager.execute(["echo", "x"], ".", 5, None)
    assert outcome.status == ToolStatus.session_lost


def test_docker_backend_requires_the_policy_switch(tmp_path, monkeypatch):
    settings = Settings.load()
    policy = dict(settings.policy)
    executor = dict(policy.get("executor", {}))
    executor["backend"] = "docker"
    executor["docker_enabled"] = False
    policy["executor"] = executor
    monkeypatch.setattr(settings, "policy", policy)
    with pytest.raises(RuntimeError, match="docker_enabled"):
        SandboxManager(settings, tmp_path / "ws", "base")


# ---------- T16: the Docker isolation flags ----------
def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def test_docker_command_carries_the_isolation_flags(tmp_path):
    """The container flags are checked without needing a running daemon."""
    rt = DockerRuntime(tmp_path / "ws", [], cpu=2, memory_mb=1024, pids_limit=64)
    cmd = rt._run_command("ctf-test", ["python", "-c", "print(1)"], tmp_path / "ws")
    joined = " ".join(cmd)
    assert "--network none" in joined
    assert "--read-only" in joined
    assert "--cap-drop ALL" in joined
    assert "--security-opt no-new-privileges" in joined
    assert "--user 65534:65534" in joined
    assert "--cpus 2" in joined
    assert "--memory 1024m" in joined
    assert "--pids-limit 64" in joined
    assert "--privileged" not in joined
    assert "--cap-add" not in joined
    assert "docker.sock" not in joined
    # The host path is mounted once, as the workspace, and nothing else.
    mounts = [part for part in cmd if part.startswith("/") and ":/workspace" in part]
    assert len(mounts) == 1 and mounts[0].startswith(str(tmp_path))


def test_a_subdirectory_cwd_keeps_the_workspace_visible(tmp_path):
    """Both backends must agree: cwd is the subdirectory, `..` is the workspace.

    Mounting the subdirectory itself made the rest of the workspace invisible and
    turned `../out.txt` into a write outside the mount, so the same model action
    behaved differently depending on the backend.
    """
    ws = tmp_path / "ws"
    (ws / "scripts").mkdir(parents=True)
    rt = DockerRuntime(ws, [], cpu=1, memory_mb=512, pids_limit=64)
    cmd = rt._run_command("ctf-test", ["true"], ws / "scripts")
    assert cmd[cmd.index("--workdir") + 1] == "/workspace/scripts"
    volume = cmd[cmd.index("--volume") + 1]
    assert volume.startswith(str(ws)) and volume.endswith(":/workspace:rw")
    # and the workspace root itself still means the workspace root
    root_cmd = rt._run_command("ctf-test", ["true"], ws)
    assert root_cmd[root_cmd.index("--workdir") + 1] == "/workspace"


@pytest.mark.runtime
def test_docker_runtime_runs_a_command_in_isolation(tmp_path):
    if not _docker_available():
        pytest.skip("docker daemon is not available")
    rt = DockerRuntime(tmp_path / "ws", [])
    rt.prepare()
    try:
        outcome = rt.execute(["python", "-c", "print('inside')"], ".", 60, None)
        assert outcome.status == ToolStatus.ok, outcome.stderr.decode("utf-8", "replace")
        assert b"inside" in outcome.stdout
    finally:
        rt.close()
    assert rt.status() == RuntimeStatus.closed


@pytest.mark.runtime
def test_docker_runtime_has_no_network_by_default(tmp_path):
    if not _docker_available():
        pytest.skip("docker daemon is not available")
    rt = DockerRuntime(tmp_path / "ws", [])
    rt.prepare()
    try:
        outcome = rt.execute(
            ["python", "-c", "import socket;socket.create_connection(('1.1.1.1',80),3)"],
            ".", 60, None)
        assert outcome.status != ToolStatus.ok, "the container must not reach the network"
    finally:
        rt.close()
