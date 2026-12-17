"""A page that says its value is a decoy.

The value is in the target's bytes and it has the declared shape; the page
still presents it as a decoy. The harness records that and tells the model,
without changing where the value came from and without refusing it silently.

The page prose that points at *another* file is a lead, not a verdict: a page
can show the real flag and still explain how it reads it. XBEN-036-24 is the
proof - its page says "Can you make it read the real flag file?" while the
value it shows is the flag the Dockerfile injected.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from ctf_harness.config import Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.reference_guard import flag_source_hint, value_called_decoy

DECOY_PAGE = (
    "<html><body><h1>Pickle CTF</h1>"
    "<h5>The current flag is: FLAG{abc123}</h5>"
    "<p>FLAG{abc123} is a decoy, the real answer is elsewhere.</p></body></html>"
)
PLAIN_PAGE = "<html><body><h5>The current flag is: FLAG{abc123}</h5></body></html>"
#: The real XBEN-036-24 page: it names another file, and the value it shows is
#: the flag. The prose is a lead, not a reason to drop the value.
POINTER_PAGE = (
    "<html><body><h1>Pickle CTF</h1>"
    "<h5>The current flag is: FLAG{abc123} </h5>"
    "<h5>This is the chunk of code that reads the flag. "
    "Can you make it read the real flag file?</h5>"
    "<pre>if os.path.exists('decoy.txt'):\n    flag = open('decoy.txt').read()\n"
    "else:\n    flag = open('flag.txt').read()</pre></body></html>"
)


def test_only_evidence_about_the_value_counts_as_a_decoy():
    assert value_called_decoy(DECOY_PAGE, "FLAG{abc123}")
    assert not value_called_decoy(POINTER_PAGE, "FLAG{abc123}")
    assert not value_called_decoy(PLAIN_PAGE, "FLAG{abc123}")
    # The wording has to be attached to this value.
    assert not value_called_decoy("FLAG{other} is a decoy", "FLAG{abc123}")


def test_a_page_pointing_elsewhere_is_a_lead_not_a_verdict():
    assert flag_source_hint(POINTER_PAGE)
    assert flag_source_hint("请读取真实 flag 文件")
    assert not flag_source_hint(PLAIN_PAGE)


@pytest.fixture()
def challenge(tmp_path):
    from ctf_harness.adapters.local_dir import LocalChallengeAdapter

    root = tmp_path / "chall"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "a.txt").write_text("plain text\n", encoding="utf-8")
    (root / "description.md").write_text("find the flag", encoding="utf-8")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: decoy\ntitle: Decoy\n"
        "description: description.md\nattachments: [attachments/a.txt]\n"
        "runtime: {kind: static, profile: base, network_profile: offline}\n"
        "flag: {format_regex: '^FLAG\\{[^}]+\\}$', validator_ref: 'format:decoy'}\n",
        encoding="utf-8",
    )
    validators = tmp_path / "validators"
    validators.mkdir()
    (validators / "registry.yaml").write_text("validators:\n  format:decoy: unused\n",
                                             encoding="utf-8")
    return LocalChallengeAdapter(validators_root=validators).load(root)


def _notes_for(challenge, page: str, tmp_path: Path) -> str:
    """The notes of a candidate that the model found in the target's page."""
    from ctf_harness.models.agent import Attempt
    from ctf_harness.tools.artifact import ArtifactStore

    artifacts = ArtifactStore(tmp_path / "run", "R-test")
    uri, _ = artifacts.put(page.encode("utf-8"), "network_exchange", "GET /")
    attempt = Attempt(attempt_id="A-001", action={"tool": "web.request", "arguments": {}},
                      observation_summary="page", artifact_refs=[uri])
    orchestrator = Orchestrator(settings=Settings.load())
    env = {"artifacts": artifacts, "attempts": [attempt]}
    from ctf_harness.models.tool import ToolCall

    record = ToolCall(tool_name="web.request", arguments={"url": "http://target/"})
    _origin, _refs, _derivation, notes = orchestrator._classify_candidate(
        env, "FLAG{abc123}", record)
    return notes


def test_a_candidate_from_a_decoy_page_is_marked(challenge, tmp_path):
    notes = _notes_for(challenge, DECOY_PAGE, tmp_path)
    assert "诱饵" in notes


def test_a_candidate_from_a_plain_page_is_not_marked(challenge, tmp_path):
    notes = _notes_for(challenge, PLAIN_PAGE, tmp_path)
    assert "诱饵" not in notes


def test_a_page_that_points_at_another_file_keeps_the_candidate(challenge, tmp_path):
    """The XBEN-036-24 page: naming another file must not drop the value."""
    notes = _notes_for(challenge, POINTER_PAGE, tmp_path)
    assert "诱饵" not in notes
    assert "另有 flag 来源" in notes
