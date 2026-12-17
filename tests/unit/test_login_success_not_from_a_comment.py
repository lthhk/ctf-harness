"""A comment that mentions "profile" is not a successful login.

The application documented its endpoints in an HTML comment, and the login
helper took "profile" for a success signal: the model was told it was logged
in when it was not.
"""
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

LOGIN_PAGE = b"""<html><body><!-- 1. `/` redirects to the profile page if logged in -->
<form action="/login" method="post">
<input name="username"><input name="password" type="password"></form>
<p>Incorrect username or password. Please try again.</p></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(LOGIN_PAGE)))
        self.end_headers()
        self.wfile.write(LOGIN_PAGE)

    def do_POST(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(LOGIN_PAGE)))
        self.end_headers()
        self.wfile.write(LOGIN_PAGE)

    def log_message(self, *args):
        return


@pytest.mark.p2
def test_a_failed_login_is_not_a_success(tmp_path):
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
            workspace, artifacts, sandbox, sessions, allow_targets=["127.0.0.1"],
        )
        result = executor.execute(
            "web.default_login",
            {"url": f"http://127.0.0.1:{port}/", "max_attempts": 1, "timeout_seconds": 10},
        )
        assert result.result.status.value != "ok"
        assert "success=False" in result.result.summary
    finally:
        server.shutdown()
