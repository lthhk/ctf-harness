"""HTTP responses are kept whole in artifacts while the model sees a bounded preview."""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ctf_harness.config import Settings
from ctf_harness.sandbox.manager import SandboxManager
from ctf_harness.tools.artifact import ArtifactStore
from ctf_harness.tools.executor import SandboxExecutor
from ctf_harness.tools.session import SessionManager
from ctf_harness.tools.workspace import Workspace


TAIL = b"TAIL_MARKER_AFTER_THE_PREVIEW_WINDOW"
BIG_BODY = b"<html><body>" + b"padding-" * 3000 + TAIL + b"</body></html>"


class _BigHandler(BaseHTTPRequestHandler):
    def _send(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(BIG_BODY)))
        self.end_headers()
        self.wfile.write(BIG_BODY)

    def do_GET(self):
        self._send()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        self._send()

    def log_message(self, *args):
        return


@pytest.fixture()
def big_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _BigHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def _executor(tmp_path, *, max_output=128, max_artifact=4 * 1024 * 1024):
    settings = Settings.load()
    workspace = Workspace(tmp_path / "workspace")
    artifacts = ArtifactStore(tmp_path / "run", "R-test")
    sandbox = SandboxManager(settings, workspace.root, "web-basic")
    sessions = SessionManager("R-test", workspace.root, settings)
    executor = SandboxExecutor(
        workspace, artifacts, sandbox, sessions,
        max_output_bytes=max_output,
        max_artifact_bytes=max_artifact,
        allow_targets=["127.0.0.1"],
    )
    return executor, artifacts


def test_web_request_keeps_the_tail_in_the_artifact(tmp_path, big_server):
    executor, artifacts = _executor(tmp_path)
    result = executor.execute(
        "web.request", {"url": f"http://127.0.0.1:{big_server}/big"},
    )
    assert result.result.truncated is True
    assert result.result.truncated_reason == "model_preview_limit"
    assert "TAIL_MARKER" not in result.result.summary
    stored = artifacts.get(result.result.stdout_artifact)
    assert stored == BIG_BODY
    assert stored.endswith(TAIL + b"</body></html>")
    assert result.result.metrics["response_bytes"] == len(BIG_BODY)


def test_web_upload_keeps_the_tail_in_the_artifact(tmp_path, big_server):
    executor, artifacts = _executor(tmp_path)
    executor.workspace.write("upload.txt", "payload")
    result = executor.execute(
        "web.upload",
        {"url": f"http://127.0.0.1:{big_server}/upload",
         "field": "file", "workspace_path": "upload.txt"},
    )
    assert result.result.truncated is True
    stored = artifacts.get(result.result.stdout_artifact)
    assert stored == BIG_BODY


def test_artifact_storage_cap_is_explicit_and_observable(tmp_path, big_server):
    executor, artifacts = _executor(tmp_path, max_output=64, max_artifact=256)
    result = executor.execute(
        "web.request", {"url": f"http://127.0.0.1:{big_server}/big"},
    )
    assert result.result.truncated is True
    assert result.result.truncated_reason == "artifact_limit"
    stored = artifacts.get(result.result.stdout_artifact)
    assert stored is not None and len(stored) == 256
    assert result.result.metrics["response_bytes"] == 256
