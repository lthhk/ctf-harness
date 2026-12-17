"""T26: Skill versions, progressive disclosure and the experience archive (design doc §8)."""
from __future__ import annotations

import json

import pytest

from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.models.events import EventType
from ctf_harness.evolution.experience_archive import ArchiveError, archive_run
from ctf_harness.skills.loader import SkillLoader
from ctf_harness.storage.database import Database
from ctf_harness.storage.repository import SqliteRunStore, TestRepository


@pytest.fixture
def loader():
    return SkillLoader(PROJECT_ROOT / "skill_registry")


def test_the_catalog_lists_every_skill_without_its_body(loader):
    entries = loader.list_entries()
    assert entries, "the skill registry must not be empty"
    for entry in entries:
        assert set(entry) == {"id", "name", "version", "description", "tags"}
        assert entry["id"] and entry["version"]
        assert entry["description"]
        # The catalog never carries the body.
        assert "body" not in entry


def test_reading_a_skill_returns_its_body_and_references(loader):
    skill = loader.read("crypto-rsa")
    assert skill is not None
    assert skill["name"] == "crypto-rsa" and skill["version"]
    assert skill["body"]
    # SKILL.md is the entry file; playbook.md stays accepted; a manifest-only skill
    # falls back to its own structure.
    assert skill["entry_file"] in ("SKILL.md", "playbook.md", "SKILL.yaml")
    assert isinstance(skill["references"], list)


def test_rule_skills_expose_triggers_and_a_body(loader):
    for skill_id in ("ctf-router", "crypto-analysis", "rev-analysis",
                     "pwn-analysis", "misc-forensics"):
        skill = loader.read(skill_id)
        assert skill is not None and skill["body"]
        assert skill["entry_file"] == "SKILL.md"
        assert skill["trigger_conditions"]
        assert skill["common_traps"]


def test_the_catalog_summary_exposes_triggers(loader):
    entries = loader.list_entries()
    assert any("触发:" in entry["description"] for entry in entries)


def test_an_existing_playbook_is_still_accepted(loader):
    """The entry file is SKILL.md, but playbook.md keeps working: no forced migration."""
    skill = loader.read("web-recon")
    assert skill is not None
    assert skill["entry_file"] == "playbook.md"
    assert skill["body"]


def test_reading_an_unknown_skill_returns_nothing(loader):
    assert loader.read("does-not-exist") is None


def test_the_skill_versions_are_pinned_in_the_run_manifest():
    """A run records the version of every skill it selected."""
    from ctf_harness.adapters.local_dir import LocalChallengeAdapter
    from ctf_harness.core.orchestrator import Orchestrator
    from ctf_harness.llm.gateway import Gateway
    from ctf_harness.llm.mock_adapter import MockLLMClient
    from ctf_harness.skills.router import SkillRouter

    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    client = MockLLMClient(PROJECT_ROOT / "tests" / "fixtures" / "mock_rsa_sequence.jsonl")
    gateway = Gateway(client, {}, retry_delay=0)
    orch = Orchestrator(settings=Settings.load(),
                        skill_router=SkillRouter(PROJECT_ROOT / "skill_registry"))
    result = orch.solve(loaded, gateway, mock=True, max_steps=20)
    manifest = json.loads((result.run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    versions = manifest["skill_versions"]
    assert versions, "the RSA challenge must select a skill"
    assert all(isinstance(v, str) and v for v in versions.values())
    catalog = {e["id"]: e["version"] for e in SkillLoader(PROJECT_ROOT / "skill_registry").list_entries()}
    for name, version in versions.items():
        assert catalog.get(name) == version, f"{name} is not pinned to its registry version"


def test_only_real_model_runs_can_be_archived(tmp_path):
    store = TestRepository(Database(tmp_path / "harness.sqlite3"))
    try:
        store.begin_run("R-mock", None, {}, "c", "mock", "test")
        with pytest.raises(ArchiveError):
            archive_run(store, "R-mock", tmp_path / "corpus")
    finally:
        store.close()


def test_the_experience_record_keeps_the_verdict_and_the_failure_reason(tmp_path):
    store = SqliteRunStore(Database(tmp_path / "harness.sqlite3"))
    try:
        store.begin_run("R-real", None, {}, "c", "qwen3-14b", "real_model")
        store.append_event("R-real", EventType.run_started, {"model": "qwen3-14b"})
        store.append_event("R-real", EventType.run_finished, {"status": "EXHAUSTED"})
        store.save_snapshot("R-real", status="EXHAUSTED", verification_status="NOT_CHECKED",
                            stop_code="max_steps_reached")
        path = archive_run(store, "R-real", tmp_path / "corpus")
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["source_run"] == "R-real"
        assert payload["verification_status"] == "NOT_CHECKED"
        assert payload["verified"] is False
        assert payload["stop_code"] == "max_steps_reached"
        assert payload["failure_attribution"] == "budget_terminated"
        assert path.name == "R-real.json"
    finally:
        store.close()
