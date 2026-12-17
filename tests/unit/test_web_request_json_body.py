"""A JSON body the agent writes as an object.

Hand-escaping a nested GraphQL query is where small models break: the braces
and the quotes have to line up twice.  The tool takes the object and does the
serialising.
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
        body = self.rfile.read(length)
        payload = (self.headers.get("Content-Type", "") + "|" + body.decode()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        return


@pytest.mark.p2
def test_a_json_object_is_serialised_and_typed(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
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
            {"url": f"http://127.0.0.1:{port}/graphql/", "method": "POST",
             "json": {"query": "query { jobs(jobType: \"x' OR '1'='1\") { id } }"}},
        )
        body = result.raw_stdout.decode()
        assert body.startswith("application/json|")
        assert "jobs(jobType" in body
    finally:
        server.shutdown()


@pytest.mark.p2
def test_a_malformed_json_body_is_rejected_before_it_reaches_the_target(tmp_path):
    """A body the model escaped by hand never arrives as JSON.

    The target would answer with a generic parse error and the model would
    blame the endpoint; the tool says what is actually wrong.
    """
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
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
            {"url": f"http://127.0.0.1:{port}/graphql/", "method": "POST",
             "headers": {"Content-Type": "application/json"},
             "data": '{"query": "query { jobs(jobType: "x\") }"}'},
        )
        assert result.result.status.value == "invalid_arguments"
        assert "不是合法 JSON" in result.result.summary
        assert "json" in result.result.summary
    finally:
        server.shutdown()


@pytest.mark.p2
def test_a_form_body_is_not_mistaken_for_json(tmp_path):
    """A urlencoded body starts with a letter, not a brace: it passes."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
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
            {"url": f"http://127.0.0.1:{port}/login", "method": "POST",
             "params": {"username": "a", "password": "b"}},
        )
        assert result.result.status.value == "ok"
    finally:
        server.shutdown()
