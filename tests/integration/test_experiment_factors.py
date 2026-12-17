"""Experiment factors and task versioning (plan W1/W5).

  * the declared factors really change what the run may use;
  * a changed task file is a new task version, not a silent swap.
"""
from __future__ import annotations

import json

import pytest

from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.service.run_service import RunService


def _events(result, name):
    return [e for e in result.events if e.event_type.value == name]


@pytest.mark.p1
def test_disabled_factors_hide_their_tools(tmp_path):
    """Group A runs without knowledge and without skills."""
    settings = Settings.load()
    settings.home = tmp_path
    from ctf_harness.adapters.local_dir import LocalChallengeAdapter
    loaded = LocalChallengeAdapter(validators_root=settings.validators_root).load(
        PROJECT_ROOT / "challs" / "rsa-basic")
    client = MockLLMClient()
    client.set_actions([
        {"kind": "tool_call", "tool_name": "workspace.read",
         "arguments": {"path": "attachments/note.txt"}},
        {"kind": "finish", "status": "abort"},
    ])
    orch = Orchestrator(settings=settings)
    result = orch.solve(loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=5,
                        experiment={"knowledge": False, "skills": False})
    # The base loop still works without the knowledge and skill factors.
    assert _events(result, "tool.started")
    assert not result.state.context.injected_skills
    assert not _events(result, "knowledge.retrieved")


@pytest.mark.p1
def test_the_experiment_factors_are_visible_in_the_run():
    from ctf_harness.adapters.local_dir import LocalChallengeAdapter
    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    client = MockLLMClient()
    client.set_actions([{"kind": "finish", "status": "abort"}])
    orch = Orchestrator(settings=Settings.load())
    result = orch.solve(loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=3,
                        experiment={"knowledge": False, "skills": False, "progress_policy": False})
    assert not _events(result, "progress.assessed"), "the progress policy is off in this group"


@pytest.mark.p1
def test_a_changed_task_file_is_a_new_task_version(tmp_path):
    """The same challenge id with different content is a different task."""
    settings = Settings.load()
    settings.home = tmp_path
    service = RunService(settings, recover=False)
    try:
        challenge = tmp_path / "chall"
        (challenge / "attachments").mkdir(parents=True)
        (challenge / "attachments" / "a.txt").write_text("one", encoding="utf-8")
        (challenge / "description.md").write_text("d", encoding="utf-8")
        (challenge / "challenge.yaml").write_text(
            "schema_version: 1\nchallenge_id: versioned\ntitle: V\n"
            "description: description.md\nattachments: [attachments/a.txt]\n"
            "runtime: {kind: static, profile: base, network_profile: offline}\n"
            "flag: {format_regex: '^flag\\{[^}]+\\}$', validator_ref: 'local:rsa-basic'}\n",
            encoding="utf-8")
        first = service.register_task(challenge)
        again = service.register_task(challenge)
        assert first["task_id"] == again["task_id"], "the same content is the same task"
        (challenge / "attachments" / "a.txt").write_text("two", encoding="utf-8")
        changed = service.register_task(challenge)
        assert changed["task_id"] != first["task_id"], "changed content is a new version"
        assert changed["challenge_digest"] != first["challenge_digest"]
    finally:
        service.close()


@pytest.mark.p1
def test_the_registered_catalog_task_is_authoritative(tmp_path):
    """The run follows the registration, not a source file that changed afterwards."""
    settings = Settings.load()
    settings.home = tmp_path / "home"
    catalog = tmp_path / "catalog.json"
    catalog.write_text(json.dumps({
        "version": 1, "mode": "blackbox",
        "tasks": [{
            "id": "T-1", "url": "http://127.0.0.1:9/", "level": 1,
            "goal": "原始目标说明",
        }],
    }), encoding="utf-8")
    service = RunService(settings, recover=False)
    try:
        registered = service.register_catalog_task(catalog, "T-1")
        # The catalog changes after the registration.
        catalog.write_text(json.dumps({
            "version": 1, "mode": "blackbox",
            "tasks": [{
                "id": "T-1", "url": "http://127.0.0.1:9/", "level": 1,
                "goal": "被改过的目标说明",
            }],
        }), encoding="utf-8")
        loaded = service.load_registered_task(registered["task_id"])
        assert "原始目标说明" in loaded.description_text
        assert "被改过的" not in loaded.description_text
    finally:
        service.close()


@pytest.mark.p1
def test_a_changed_local_task_is_a_conflict_not_a_silent_swap(tmp_path):
    """Local tasks are version-checked before the run starts."""
    settings = Settings.load()
    settings.home = tmp_path / "home"
    challenge = tmp_path / "chall"
    (challenge / "attachments").mkdir(parents=True)
    (challenge / "attachments" / "a.txt").write_text("one", encoding="utf-8")
    (challenge / "description.md").write_text("d", encoding="utf-8")
    (challenge / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: versioned\ntitle: V\n"
        "description: description.md\nattachments: [attachments/a.txt]\n"
        "runtime: {kind: static, profile: base, network_profile: offline}\n"
        "flag: {format_regex: '^flag\\{[^}]+\\}$', validator_ref: 'local:rsa-basic'}\n",
        encoding="utf-8")
    service = RunService(settings, recover=False)
    try:
        registered = service.register_task(challenge)
        (challenge / "attachments" / "a.txt").write_text("two", encoding="utf-8")
        from ctf_harness.service import Conflict
        with pytest.raises(Conflict):
            service.load_registered_task(registered["task_id"])
    finally:
        service.close()
