"""An accepted POST must not break the run.

The post-outcome note reused the name of the attempt outcome, so the attempt
was recorded with a sentence in its outcome field and the run died with a
validation error.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.run import RunStatus
from ctf_harness.verify.flag_validator import LocalFlagValidator

FLAG = "flag{known_to_the_test}"
FORMAT_REGEX = r"^flag\{[^}]+\}$"

REGISTER_PAGE = b"""<html><body><form method="post" action="/register">
<input name="username"><input name="password" type="password">
<input name="email" type="email"></form></body></html>"""

LOGIN_PAGE = b"""<html><body><form method="post" action="/login">
<input name="username"><input name="password" type="password"></form></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(REGISTER_PAGE)))
        self.end_headers()
        self.wfile.write(REGISTER_PAGE)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.rfile.read(length)
        body = LOGIN_PAGE
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@pytest.fixture
def challenge(tmp_path):
    root = tmp_path / "chall"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "note.txt").write_text("x")
    (root / "description.md").write_text("find the flag")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: unit\ntitle: Unit\n"
        "description: description.md\nattachments: [attachments/note.txt]\n"
        "runtime: {kind: static, profile: web-basic, network_profile: offline}\n"
        f"flag: {{format_regex: '{FORMAT_REGEX}', validator_ref: 'local:unit'}}\n",
        encoding="utf-8",
    )
    validators = tmp_path / "validators"
    validators.mkdir()
    (validators / "registry.yaml").write_text(
        "validators:\n  local:unit: unit.flag.json\n", encoding="utf-8")
    import hashlib
    salt = "unit-test-salt"
    (validators / "unit.flag.json").write_text(json.dumps({
        "salt": salt,
        "digest": hashlib.sha256((salt + FLAG).encode()).hexdigest(),
    }), encoding="utf-8")
    loaded = LocalChallengeAdapter(validators_root=validators).load(root)
    return loaded, validators


@pytest.mark.p1
def test_an_accepted_post_keeps_the_run_alive(challenge):
    loaded, validators = challenge
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        client = MockLLMClient()
        client.set_actions([
            {"kind": "tool_call", "tool_name": "web.request",
             "arguments": {"url": f"http://127.0.0.1:{port}/register", "method": "POST",
                           "data": "username=u&password=p&email=e@x.com"}},
            {"kind": "tool_call", "tool_name": "candidate.submit",
             "arguments": {"candidate": FLAG}},
        ])
        orch = Orchestrator(settings=Settings.load(),
                            local_validator=LocalFlagValidator(validators_root=validators))
        result = orch.solve(loaded, Gateway(client, {}, retry_delay=0),
                             mock=True, max_steps=6)
        assert result.state.status is not RunStatus.FAILED
        failed = [e for e in result.events if e.event_type.value == "run.failed"]
        assert not failed, failed[0].data if failed else ""
    finally:
        server.shutdown()
