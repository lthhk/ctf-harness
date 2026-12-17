"""A failed default check has to say where to go next.

The summary used to be one line about the last attempt, so the model tried
the next guess, and the next, and then gave up on the whole task - while the
page was serving the flag from a file endpoint.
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

LOGIN_PAGE = b"""<html><body><form action="/login" method="post">
<input name="username"><input name="password" type="password"></form></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(LOGIN_PAGE)))
        self.end_headers()
        self.wfile.write(LOGIN_PAGE)

    def do_POST(self):
        body = b"<html><body>Incorrect username or password. Please try again.</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@pytest.mark.p2
def test_the_failure_names_what_was_tried_and_where_to_look(tmp_path):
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
            {"url": f"http://127.0.0.1:{port}/", "max_attempts": 2, "timeout_seconds": 10},
        )
        summary = result.result.summary
        assert "admin" in summary
        assert "默认凭据已全部尝试完" in summary
        assert "回到侦察" in summary
    finally:
        server.shutdown()
