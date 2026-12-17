"""The same mock script must give the same run through every entry point.

Plan W1 acceptance: local/catalog × CLI/service/eval reach an equivalent state
and an equivalent event sequence.
"""
from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.cli import app
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.service.run_service import RunService

SCRIPT = [
    {"kind": "tool_call", "tool_name": "workspace.write",
     "arguments": {"path": "out.txt", "content": "flag{202411041337}\n"}},
    {"kind": "tool_call", "tool_name": "workspace.read", "arguments": {"path": "out.txt"}},
    {"kind": "tool_call", "tool_name": "candidate.submit",
     "arguments": {"candidate": "flag{202411041337}"}},
]


def _script_path(tmp_path):
    path = tmp_path / "script.jsonl"
    path.write_text("".join(json.dumps(action) + "\n" for action in SCRIPT), encoding="utf-8")
    return path


def _event_types(result) -> list[str]:
    return [event.event_type.value for event in result.events]


def _all_service_event_types(service: RunService, run_id: str) -> list[str]:
    """Every event type of a run, read page by page.

    `service.events(run_id)` returns one page (50 by default), so comparing it
    with a full list silently compares a truncated sequence: a run that emits
    `run.succeeded` after the first page looks like it never succeeded.
    """
    out: list[str] = []
    cursor = 0
    while True:
        items = service.events(run_id, after_seq=cursor)["items"]
        if not items:
            break
        out.extend(str(event["event_type"]) for event in items)
        last = max(int(event["seq"]) for event in items)
        if last <= cursor:
            break
        cursor = last
    return out


@pytest.mark.p1
def test_the_cli_and_the_service_agree_on_the_same_script(tmp_path):
    settings = Settings.load()
    settings.home = tmp_path / "home"
    script = _script_path(tmp_path)

    service = RunService(settings, recover=False)
    try:
        task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
        snap, _ = service.create_run(task["task_id"], mock=True, mock_script=script)
        final = service.wait(snap["run_id"], timeout=60)
        service_events = _all_service_event_types(service, snap["run_id"])
    finally:
        service.close()

    runner = CliRunner()
    result = runner.invoke(app, ["solve", str(PROJECT_ROOT / "challs" / "rsa-basic"),
                                 "--mock", "--mock-script", str(script), "--json"])
    assert result.exit_code == 0, result.output
    # The machine readable summary is the last JSON document on stdout.
    payload = result.stdout[result.stdout.index("{"):]
    cli = json.loads(payload)

    assert cli["run_outcome"] == final["status"], "the outcome must not depend on the entry point"
    assert cli["verification_status"] == final["verification_status"]
    # The same story produces the same kind of events.
    assert "run.succeeded" in service_events
    assert "validation.recorded" in service_events
    assert "tool.started" in service_events


@pytest.mark.p1
def test_the_direct_orchestrator_and_the_service_agree(tmp_path):
    settings = Settings.load()
    settings.home = tmp_path / "home"
    script = _script_path(tmp_path)

    from ctf_harness.knowledge.manager import KnowledgeManager
    from ctf_harness.retrieval.router import RetrievalRouter
    from ctf_harness.skills.router import SkillRouter

    loaded = LocalChallengeAdapter(validators_root=settings.validators_root).load(
        PROJECT_ROOT / "challs" / "rsa-basic")
    client = MockLLMClient(script)
    retrieval = RetrievalRouter(settings)
    direct = Orchestrator(
        settings=settings, retrieval_router=retrieval,
        skill_router=SkillRouter(settings.project_root / "skill_registry"),
        knowledge_manager=KnowledgeManager(settings, retrieval_router=retrieval)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=10)

    service = RunService(settings, recover=False)
    try:
        task = service.register_task(PROJECT_ROOT / "challs" / "rsa-basic")
        snap, _ = service.create_run(task["task_id"], mock=True, mock_script=script)
        final = service.wait(snap["run_id"], timeout=60)
        service_events = _all_service_event_types(service, snap["run_id"])
    finally:
        service.close()

    assert direct.state.status.value == final["status"]
    assert direct.state.verification_status.value == final["verification_status"]
    assert _event_types(direct) == service_events


@pytest.mark.p1
def test_the_manifest_states_the_limits_the_metering_and_the_index(tmp_path):
    """W1/W5: the run says which limits applied and which knowledge it read."""
    settings = Settings.load()
    settings.home = tmp_path / "home"
    script = _script_path(tmp_path)
    loaded = LocalChallengeAdapter(validators_root=settings.validators_root).load(
        PROJECT_ROOT / "challs" / "rsa-basic")
    client = MockLLMClient(script)
    from ctf_harness.retrieval.router import RetrievalRouter
    result = Orchestrator(settings=settings,
                          retrieval_router=RetrievalRouter(settings)).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=10)
    manifest = json.loads((result.run_dir / "run_manifest.json").read_text(encoding="utf-8"))
    config = manifest["effective_config"]
    assert config["task_wall_limit_s"] > 0
    assert config["effective_wall_limit_s"] >= config["task_wall_limit_s"]
    assert config["operator_wall_cap_s"] in (None, 0) or config["effective_wall_limit_s"] <= config["operator_wall_cap_s"]
    assert config["token_metering"] == "estimated"
    assert config["tokens_limit"] > 0
    assert config["retrieval_index"].startswith("sha256:")
    assert manifest["harness_commit"] != "unknown"
    assert manifest["dependency_lock_sha256"].startswith("sha256:")
