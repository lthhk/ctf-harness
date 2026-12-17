"""A GET form submits its fields in the query string.

The model has to be able to say that.  It used to put the payload in the
request body, the server read an empty parameter, and the probe looked like
a failed SSTI test.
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


class _EchoHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = f"query={self.path}".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


def test_append_params_encodes_the_payload():
    url = SandboxExecutor._append_params(
        "http://target/greet/", {"name": "{{7*7}}", "q": "a b&c"})
    assert "name=%7B%7B7%2A7%7D%7D" in url
    assert "q=a%20b%26c" in url


def test_append_params_keeps_the_existing_query():
    assert SandboxExecutor._append_params("http://target/x?a=1", {"b": "2"}) == \
        "http://target/x?a=1&b=2"


def test_append_params_ignores_an_empty_mapping():
    assert SandboxExecutor._append_params("http://target/x", {}) == "http://target/x"
    assert SandboxExecutor._append_params("http://target/x", None) == "http://target/x"


@pytest.mark.p2
def test_the_query_parameters_reach_the_server(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _EchoHandler)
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
            "web.request",
            {"url": f"http://127.0.0.1:{port}/greet/", "params": {"name": "{{7*7}}"}},
        )
        assert result.result.status.value == "ok"
        assert "name=%7B%7B7%2A7%7D%7D" in result.result.summary
    finally:
        server.shutdown()
