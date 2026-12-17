"""The bounded default credential check must not be narrowed by one guess.

A model that names a username of its own is still doing a default check: the
account the page shows and the usual account names stay in the budget, and a
missing password means the password the page shows rather than an empty one.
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

PAGE = """<html><body>
<p>To try the app you can use the demo account:
<strong>Username:</strong> demo, <strong>Password:</strong> demo</p>
<form method="post" action="/token">
<input type="text" name="username"><input type="password" name="password">
</form></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/token":
            # The action endpoint answers POST only.
            body = b'{"detail":"Method Not Allowed"}'
            self.send_response(405)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = PAGE.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode()
        ok = "username=admin" in body and "password=demo" in body
        if ok:
            self.send_response(303)
            self.send_header("Set-Cookie", "access_token=ok; Path=/")
            self.send_header("Location", "/jobs")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        # A failed login re-renders the form, like the real target does.
        body = PAGE.replace("</form>", '<div class="alert">Incorrect username or password</div></form>').encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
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
    return SandboxExecutor(
        workspace, artifacts, sandbox, sessions,
        allow_targets=["127.0.0.1"],
    )


@pytest.mark.p2
def test_an_explicit_username_does_not_drop_the_default_set(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        executor = _executor(tmp_path)
        result = executor._web_login(
            "TC-001",
            {"url": f"http://127.0.0.1:{port}/", "username": "test"},
            default_mode=True,
        )
        assert result.result.status.value == "ok"
        # The named account was tried with the page's password, and the usual
        # account names stayed in the budget, so admin/demo was reached.
        assert "user=admin" in result.result.summary
        assert "success=True" in result.result.summary
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.p2
def test_the_page_password_is_used_when_no_password_is_given(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        executor = _executor(tmp_path)
        result = executor._web_login(
            "TC-001",
            {"url": f"http://127.0.0.1:{port}/"},
            default_mode=True,
        )
        assert result.result.status.value == "ok"
        assert "user=admin" in result.result.summary
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.p2
def test_the_form_action_url_falls_back_to_the_page_that_carries_the_form(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        executor = _executor(tmp_path)
        result = executor._web_login(
            "TC-001",
            {"url": f"http://127.0.0.1:{port}/token", "username": "admin"},
            default_mode=True,
        )
        assert result.result.status.value == "ok"
        assert "user=admin" in result.result.summary
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.p2
def test_the_model_pair_does_not_displace_the_privileged_default(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        executor = _executor(tmp_path)
        # The model guessed admin/admin; the target accepts admin with the
        # password the page shows. The default set has to stay in the budget.
        result = executor._web_login(
            "TC-001",
            {"url": f"http://127.0.0.1:{port}/",
             "username": "admin", "password": "admin"},
            default_mode=True,
        )
        assert result.result.status.value == "ok"
        assert "user=admin" in result.result.summary
        assert "success=True" in result.result.summary
    finally:
        server.shutdown()
        server.server_close()
