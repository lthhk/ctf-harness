"""The probe reports the address the target sees as ours.

A challenge that asks us to be called back -- an SSRF callback, a reverse
shell -- needs it, and one run used `example.com` instead because nothing in
the sandbox told it what its own address was.
"""
from __future__ import annotations

import json
from pathlib import Path

from ctf_harness.tools.artifact import ArtifactStore
from ctf_harness.tools.executor import SandboxExecutor
from ctf_harness.tools.workspace import Workspace


def test_the_probe_reports_our_own_addresses(tmp_path: Path):
    executor = SandboxExecutor(Workspace(tmp_path), ArtifactStore(tmp_path / "artifacts", "R-test"),
                               None, None)  # type: ignore[arg-type]
    result = executor.execute("sandbox.probe", {}).result
    payload = json.loads(result.summary)
    assert "addresses" in payload
    assert isinstance(payload["addresses"], list)
    assert all(not address.startswith("127.") for address in payload["addresses"])
    assert "回调" in payload["addresses_note"]
