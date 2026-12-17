"""Base64 of a credential is where a model gets it wrong.

One mistyped character and every request answers 401, which reads like the
target refusing rather than the client mistyping.  The tool takes the
credential and does the encoding; the observation says so when the target
asks for one.
"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ctf_harness.config import Settings
from ctf_harness.core.observation_reducer import reduce_web_observation
from ctf_harness.sandbox.manager import SandboxManager
from ctf_harness.tools.artifact import ArtifactStore
from ctf_harness.tools.executor import SandboxExecutor
from ctf_harness.tools.session import SessionManager
from ctf_harness.tools.workspace import Workspace


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Basic "):
            body = b"welcome"
            self.send_response(200)
        else:
            body = b"denied"
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Authentication required"')
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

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
def test_basic_auth_is_encoded_by_the_tool(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        executor = _executor(tmp_path)
        result = executor.execute(
            "web.request",
            {"url": f"http://127.0.0.1:{port}/", "method": "GET",
             "basic_auth": {"username": "natas5", "password": "e4z2Noy3oqwPJUWzJH0dseN67Cn1sy2M"}},
        )
        assert result.result.status.value == "ok"
        assert b"welcome" in result.raw_stdout
    finally:
        server.shutdown()


@pytest.mark.p2
def test_login_falls_back_to_basic_auth(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        executor = _executor(tmp_path)
        result = executor.execute(
            "web.login",
            {"url": f"http://127.0.0.1:{port}/", "username": "natas5",
             "password": "e4z2Noy3oqwPJUWzJH0dseN67Cn1sy2M"},
        )
        assert result.result.status.value == "ok"
        assert (result.extra or {}).get("success") is True
    finally:
        server.shutdown()


def test_a_401_with_a_basic_challenge_says_how_to_authenticate():
    reduced = reduce_web_observation(
        "http://target/", 401, {"WWW-Authenticate": 'Basic realm="Authentication required"'},
        b"<html>401</html>")
    assert "auth_hint:" in reduced
    assert "basic_auth" in reduced
