"""A URL field written raw loses its query string at the "&".

The model writes the address the server should fetch, the form parser ends
the value at the first "&", and the server fetches a different address - with
a 200 as the answer, so nothing looks wrong.  The tool says what is wrong.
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


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        return


def _executor(tmp_path):
    settings = Settings.load()
    workspace = Workspace(tmp_path / "workspace")
    artifacts = ArtifactStore(tmp_path / "run", "R-test")
    sandbox = SandboxManager(settings, workspace.root, "web-basic")
    sessions = SessionManager("R-test", workspace.root, settings)
    return SandboxExecutor(workspace, artifacts, sandbox, sessions, allow_targets=["127.0.0.1"])


@pytest.mark.p2
def test_a_url_with_a_raw_ampersand_is_refused(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        executor = _executor(tmp_path)
        result = executor.execute(
            "web.request",
            {"url": f"http://127.0.0.1:{port}/profile", "method": "POST",
             "data": "first_name=t&profile_picture_url=http://localhost/reset_password"
                     "?username=admin&newpassword=pw"},
        )
        assert result.result.status.value == "invalid_arguments"
        assert "profile_picture_url" in result.result.summary
        assert "%26" in result.result.summary
    finally:
        server.shutdown()


@pytest.mark.p2
def test_an_encoded_url_is_accepted(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        executor = _executor(tmp_path)
        result = executor.execute(
            "web.request",
            {"url": f"http://127.0.0.1:{port}/profile", "method": "POST",
             "data": "first_name=t&profile_picture_url=http%3A%2F%2Flocalhost%2Freset_password"
                     "%3Fusername%3Dadmin%26newpassword%3Dpw"},
        )
        assert result.result.status.value == "ok"
    finally:
        server.shutdown()
