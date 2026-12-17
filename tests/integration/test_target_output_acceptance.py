"""A run that ends: the delivered value passed the validator, or it did not.

There is no third outcome: a run that ends is either solved - the validator
accepted the value it delivered - or it is not.
"""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.run import RunStatus, VerificationStatus

FLAG = "FLAG{from-the-target}"


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = f"the deliverable is {FLAG}".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@pytest.fixture()
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}/"
    finally:
        srv.shutdown()


def _challenge(tmp_path, url: str):
    """A task with no answer to compare with: only the target's own bytes."""
    root = tmp_path / "chall"
    root.mkdir(parents=True)
    validators = tmp_path / "validators"
    validators.mkdir()
    # A declared judge without a secret: there is no answer to compare with.
    (validators / "registry.yaml").write_text(
        "validators:\n  format:blackbox: unused\n", encoding="utf-8")
    (root / "description.md").write_text("find the deliverable", encoding="utf-8")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: blackbox\ntitle: Blackbox\n"
        "description: description.md\n"
        f"target_url: '{url}'\n"
        "runtime: {kind: service, profile: web-basic, network_profile: authorized_remote}\n"
        "flag: {format_regex: '^FLAG\\{[^}]+\\}$', validator_ref: 'format:blackbox'}\n",
        encoding="utf-8")
    return LocalChallengeAdapter(validators_root=validators).load(root)


def _solve(loaded, actions, url):
    client = MockLLMClient()
    client.set_actions(actions)
    return Orchestrator(settings=Settings.load()).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6,
        allow_targets=["127.0.0.1"], network_profile="authorized_remote")


@pytest.mark.p1
def test_a_value_the_target_handed_over_is_a_success(tmp_path, server):
    loaded = _challenge(tmp_path, server)
    result = _solve(loaded, [
        {"kind": "tool_call", "tool_name": "web.request", "arguments": {"url": server}},
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": FLAG}},
    ], server)
    assert result.state.status is RunStatus.SUCCEEDED
    assert result.state.verification_status is VerificationStatus.VERIFIED
    assert result.state.final_answer == FLAG


@pytest.mark.p1
def test_a_value_the_target_never_said_is_not_a_success(tmp_path, server):
    loaded = _challenge(tmp_path, server)
    result = _solve(loaded, [
        {"kind": "tool_call", "tool_name": "web.request", "arguments": {"url": server}},
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "FLAG{made-up"}},
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "FLAG{made-up}"}},
        {"kind": "finish", "status": "abort"},
    ], server)
    assert result.state.status is not RunStatus.SUCCEEDED
    assert result.state.verification_status is VerificationStatus.REJECTED
    assert result.state.final_answer is None
