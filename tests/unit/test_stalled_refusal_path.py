"""The stalled-probe refusal must actually run.

The refusal branch builds its own `reason` string. A refactor that moved that
assignment into the wrong branch left it unreachable, and the first real run
that hit a stalled probe died with `UnboundLocalError: reason` - no unit test
covered the path, because the existing stall tests only exercise the tracker.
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

PAGE = b"<html><body>same page every time</body></html>"


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *args):
        return


@pytest.fixture
def challenge(tmp_path):
    root = tmp_path / "chall"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "note.txt").write_text("x", encoding="utf-8")
    (root / "description.md").write_text("find the flag", encoding="utf-8")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: unit\ntitle: Unit\n"
        "description: description.md\nattachments: [attachments/note.txt]\n"
        "runtime: {kind: static, profile: web-basic, network_profile: authorized_remote}\n"
        "flag: {format_regex: '^flag\\{[^}]+\\}$', validator_ref: 'local:unit'}\n",
        encoding="utf-8")
    validators = tmp_path / "validators"
    validators.mkdir()
    (validators / "registry.yaml").write_text("validators:\n  local:unit: unit.flag.json\n",
                                              encoding="utf-8")
    (validators / "unit.flag.json").write_text(json.dumps({"salt": "s", "digest": "0" * 64}),
                                               encoding="utf-8")
    return LocalChallengeAdapter(validators_root=validators).load(root), validators


def test_a_stalled_probe_is_refused_without_crashing(challenge):
    loaded, validators = challenge
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        client = MockLLMClient()
        client.set_actions([{"kind": "tool_call", "tool_name": "web.request",
                             "arguments": {"url": f"http://127.0.0.1:{port}/same"}}] * 8)
        result = Orchestrator(settings=Settings.load(),
                              local_validator=LocalFlagValidator(validators_root=validators)).solve(
            loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=8,
            network_profile="authorized_remote", allow_targets=["127.0.0.1"])

        assert result.state.status is not RunStatus.FAILED, result.state.failure_reason
        failed = [e for e in result.events if e.event_type.value == "run.failed"]
        assert not failed, failed[0].data if failed else ""
        refused = [e for e in result.events
                   if e.event_type.value == "tool.failed"
                   and str(e.data.get("status")) == "policy_denied"]
        assert refused, "the identical request must eventually be refused"
        reason = str(refused[0].data.get("summary") or "")
        # The refusal states what happened; it must not guess what kind of level
        # this is, and it must not hand over a recipe.
        assert "没有任何新信息" in reason
        for forbidden in ("预言", "blind.py", "natas"):
            assert forbidden not in reason, reason
    finally:
        server.shutdown()
