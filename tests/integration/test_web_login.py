"""P1 integration: deterministic login helper with local HTTP server."""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

from ctf_harness.config import Settings
from ctf_harness.sandbox.manager import SandboxManager
from ctf_harness.tools.artifact import ArtifactStore
from ctf_harness.tools.executor import SandboxExecutor
from ctf_harness.tools.session import SessionManager
from ctf_harness.tools.workspace import Workspace


LOGIN_HTML = b"""<html><title>Login</title><body>
<p>Username: demo, Password: demo</p>
<form method="post" action="/token">
<input name="username"><input name="password" type="password">
</form></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/jobs":
            body = b"<html><body>Logout Jobs FLAG{login-ok}</body></html>"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(LOGIN_HTML)))
        self.end_headers()
        self.wfile.write(LOGIN_HTML)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        form = parse_qs(self.rfile.read(length).decode())
        username = form.get("username", [""])[0]
        password = form.get("password", [""])[0]
        if username == "admin" and password == "demo":
            self.send_response(303)
            self.send_header("Location", "/jobs")
            self.send_header("Set-Cookie", "session=ok; Path=/")
            self.end_headers()
            return
        body = LOGIN_HTML.replace(b"<body>", b"<body><div>Incorrect username or password</div>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@pytest.mark.p1
def test_default_login_uses_bounded_admin_fallback(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        settings = Settings.load()
        workspace = Workspace(tmp_path / "ws")
        artifacts = ArtifactStore(tmp_path / "run", "R-test")
        sandbox = SandboxManager(settings, workspace.root, "web-basic")
        sessions = SessionManager("R-test", workspace.root, settings)
        executor = SandboxExecutor(
            workspace, artifacts, sandbox, sessions, allow_targets=["127.0.0.1"]
        )
        result = executor.execute(
            "web.default_login",
            {"url": f"http://127.0.0.1:{port}/", "max_attempts": 3},
        )
        assert result.result.status.value == "ok"
        assert result.extra["success"] is True
        assert result.extra["username"] == "admin"
        assert "FLAG{login-ok}" in result.result.summary or result.raw_stdout
    finally:
        server.shutdown()
        server.server_close()
