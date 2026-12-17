"""The upload tool: one file, one field, one authorized target.

The upload is a multipart request built by the harness, so the field name and
the file name have to be unable to break the header they are written into, and
the content has to come from exactly one place.
"""
from __future__ import annotations

import base64
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ctf_harness.config import Settings
from ctf_harness.sandbox.manager import SandboxManager
from ctf_harness.tools.artifact import ArtifactStore
from ctf_harness.tools.executor import SandboxExecutor
from ctf_harness.tools.session import SessionManager
from ctf_harness.tools.workspace import Workspace

RECEIVED: dict[str, object] = {}


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        RECEIVED["content_type"] = self.headers.get("Content-Type", "")
        RECEIVED["body"] = raw
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@pytest.fixture()
def executor(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    settings = Settings.load()
    workspace = Workspace(tmp_path / "workspace")
    artifacts = ArtifactStore(tmp_path / "run", "R-test")
    sandbox = SandboxManager(settings, workspace.root, "web-basic")
    sessions = SessionManager("R-test", workspace.root, settings)
    tool = SandboxExecutor(workspace, artifacts, sandbox, sessions, allow_targets=["127.0.0.1"])
    RECEIVED.clear()
    yield tool, port
    server.shutdown()


def test_the_file_reaches_the_target_unchanged(executor):
    tool, port = executor
    result = tool.execute("web.upload", {
        "url": f"http://127.0.0.1:{port}/upload",
        "field": "pickle_file",
        "filename": "payload.bin",
        "content": "cos\nsystem\n(S'flag.txt'",
        "extra_fields": {"note": "hello"},
    })
    assert result.result.status.value == "ok", result.result.summary
    body = RECEIVED["body"]
    assert isinstance(body, bytes)
    text = body.decode("utf-8", errors="replace")
    assert 'name="pickle_file"' in text
    assert 'filename="payload.bin"' in text
    assert "cos\nsystem\n(S'flag.txt'" in text
    assert 'name="note"' in text
    assert "hello" in text
    assert "multipart/form-data; boundary=" in str(RECEIVED["content_type"])


def test_binary_content_arrives_as_base64(executor):
    tool, port = executor
    payload = bytes(range(256))
    result = tool.execute("web.upload", {
        "url": f"http://127.0.0.1:{port}/upload",
        "field": "file",
        "filename": "blob.bin",
        "content_base64": base64.b64encode(payload).decode("ascii"),
    })
    assert result.result.status.value == "ok", result.result.summary
    body = RECEIVED["body"]
    assert isinstance(body, bytes)
    assert payload in body


def test_a_workspace_file_can_be_uploaded(executor):
    tool, port = executor
    tool.workspace.write("payload.txt", "from the workspace")
    result = tool.execute("web.upload", {
        "url": f"http://127.0.0.1:{port}/upload",
        "field": "file",
        "workspace_path": "payload.txt",
    })
    assert result.result.status.value == "ok", result.result.summary
    body = RECEIVED["body"]
    assert isinstance(body, bytes)
    assert b"from the workspace" in body


def test_a_target_outside_the_allowlist_is_denied(executor):
    tool, _ = executor
    result = tool.execute("web.upload", {
        "url": "http://127.0.0.2:1/upload",
        "field": "file",
        "content": "x",
    })
    assert result.result.status.value == "policy_denied"


def test_a_path_outside_the_workspace_is_denied(executor):
    tool, port = executor
    result = tool.execute("web.upload", {
        "url": f"http://127.0.0.1:{port}/upload",
        "field": "file",
        "workspace_path": "../escape.txt",
    })
    assert result.result.status.value == "invalid_arguments"


def test_two_content_sources_are_refused(executor):
    tool, port = executor
    result = tool.execute("web.upload", {
        "url": f"http://127.0.0.1:{port}/upload",
        "field": "file",
        "content": "a",
        "content_base64": base64.b64encode(b"b").decode("ascii"),
    })
    assert result.result.status.value == "invalid_arguments"


def test_the_part_name_cannot_inject_a_header(executor):
    tool, port = executor
    result = tool.execute("web.upload", {
        "url": f"http://127.0.0.1:{port}/upload",
        "field": 'file"\r\nX-Evil: 1',
        "content": "x",
    })
    assert result.result.status.value == "ok", result.result.summary
    body = RECEIVED["body"]
    assert isinstance(body, bytes)
    # The name cannot carry a line break or a quote, so no header is injected.
    assert b"\r\nX-Evil" not in body
    assert b'name="file' in body
