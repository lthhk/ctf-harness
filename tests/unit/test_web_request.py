"""P2 tests: bounded HTTP tool and target allowlist."""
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


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"FLAG{test-web-request}"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@pytest.mark.p2
def test_web_request_allowed_and_denied(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        settings = Settings.load()
        workspace = Workspace(tmp_path / "workspace")
        artifacts = ArtifactStore(tmp_path / "run", "R-test")
        sandbox = SandboxManager(settings, workspace.root, "web-basic")
        sessions = SessionManager("R-test", workspace.root, settings)
        executor = SandboxExecutor(
            workspace,
            artifacts,
            sandbox,
            sessions,
            allow_targets=["127.0.0.1"],
        )
        result = executor.execute(
            "web.request",
            {"url": f"http://127.0.0.1:{port}/"},
        )
        assert result.result.status.value == "ok"
        assert "FLAG{test-web-request}" in result.result.summary
        assert result.result.stdout_artifact.startswith("artifact://sha256/")

        denied = executor.execute(
            "web.request",
            {"url": "http://127.0.0.2:1/"},
        )
        assert denied.result.status.value == "policy_denied"
    finally:
        server.shutdown()
        server.server_close()
