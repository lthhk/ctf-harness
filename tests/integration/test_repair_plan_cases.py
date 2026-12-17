"""The remaining regression cases of the repair plan: T13, T16, T17, T32, T34, T35."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.context_manager import ContextManager
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.run import RunStatus, VerificationStatus
from ctf_harness.skills.loader import SkillLoader
from ctf_harness.storage.database import Database
from ctf_harness.storage.legacy_import import LegacyImporter
from ctf_harness.storage.repository import SqliteRunStore


def _events(result, name):
    return [e for e in result.events if e.event_type.value == name]


@pytest.mark.p1
def test_a_judge_error_is_not_an_answer_error():
    """T13: an infrastructure fault of the judge is recorded as an error."""
    class BrokenJudge:
        version = "broken-1"
        kind = "independent"

        def format_valid(self, candidate, regex):
            return True

        def validate(self, *args, **kwargs):
            from ctf_harness.verify.flag_validator import FlagValidatorError
            raise FlagValidatorError("judge unavailable")

    from ctf_harness.adapters.local_dir import LocalChallengeAdapter
    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    client = MockLLMClient()
    client.set_actions([{"kind": "tool_call", "tool_name": "candidate.submit",
                         "arguments": {"candidate": "flag{whatever}"}}])
    orch = Orchestrator(settings=Settings.load(), local_validator=BrokenJudge())
    result = orch.solve(loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=4)
    assert result.state.verification_status is VerificationStatus.ERROR
    assert not _events(result, "run.succeeded")


@pytest.mark.p1
def test_a_skill_body_is_frozen_for_the_running_run(tmp_path):
    """T16: editing the file on disk must not change a running run."""
    registry = tmp_path / "skill_registry"
    skill_dir = registry / "demo"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("# demo\n\n原始正文\n", encoding="utf-8")
    (skill_dir / "SKILL.yaml").write_text(
        "name: demo\nversion: 1.0.0\nstatus: active\n"
        "knowledge_refs: []\nproblem_pattern: demo\n", encoding="utf-8")
    loader = SkillLoader(registry)
    loader.freeze_for_run("R-1")
    (skill_dir / "SKILL.md").write_text("# demo\n\n被改过的正文\n", encoding="utf-8")
    frozen = loader.read("demo", run_id="R-1")
    fresh = loader.read("demo")
    assert "原始正文" in frozen["body"]
    assert "被改过的正文" in fresh["body"]


@pytest.mark.p1
def test_a_failing_summary_keeps_the_history_and_legal_roles():
    """T17: a broken summarizer must not erase the history."""
    from ctf_harness.models.run import RunState
    state = RunState(run_id="R-2")
    ctx = ContextManager(input_budget=2000)
    ctx.assemble(state, {"title": "t", "categories": []}, tools=[])
    for i in range(40):
        ctx.add_tool_exchange(state, ToolCallStub(f"call-{i}"), f"观察 {i} " + "x" * 200,
                              [f"artifact://sha256/{i:064x}"])

    def broken(_text: str) -> str:
        raise RuntimeError("summarizer down")

    projected = ctx.assemble(state, {"title": "t", "categories": []}, tools=[], summarizer=broken)
    roles = {m["role"] for m in projected}
    assert roles <= {"system", "user", "assistant", "tool"}, roles
    assert any(m["role"] == "tool" for m in projected), "the history must survive"


class ToolCallStub:
    def __init__(self, name: str):
        self.tool_name = name
        self.arguments = {}
        self.hypothesis_id = None
        self.expected_observation = ""


@pytest.mark.p1
def test_importing_the_same_package_twice_adds_nothing(tmp_path):
    """T32: the import is idempotent per run id and content digest."""
    source = PROJECT_ROOT / "runs"
    if not source.is_dir() or not any(source.iterdir()):
        pytest.skip("no legacy runs to import")
    package = tmp_path / "legacy"
    package.mkdir()
    copied = 0
    for entry in sorted(source.iterdir()):
        if not entry.is_dir():
            continue
        manifest = entry / "run_manifest.json"
        if not manifest.is_file():
            continue
        data = json.loads(manifest.read_text(encoding="utf-8"))
        backend = str((data.get("effective_config") or {}).get("backend") or "")
        if backend in ("mock", "test", ""):
            continue  # a mock run is excluded from the import by design
        shutil.copytree(entry, package / entry.name)
        copied += 1
        break
    if not copied:
        pytest.skip("no real-model legacy run available")
    store = SqliteRunStore(Database(tmp_path / "import.sqlite3"))
    try:
        importer = LegacyImporter(package, store, tmp_path / "diagnostics")
        first = importer.run(dry_run=False)
        second = importer.run(dry_run=False)
        assert first["real_model"]["imported"] >= 1
        assert second["real_model"]["imported"] == 0
        assert second["real_model"]["unchanged"] >= 1
    finally:
        store.close()


@pytest.mark.p1
def test_a_transcript_with_the_flag_but_no_submit_is_traced():
    """T34: the transcript carries the answer even when nothing was submitted."""
    from ctf_harness.adapters.local_dir import LocalChallengeAdapter
    from ctf_harness.core.orchestrator import Orchestrator
    from ctf_harness.llm.gateway import Gateway
    from ctf_harness.llm.mock_adapter import MockLLMClient
    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    client = MockLLMClient()
    client.set_actions([
        {"kind": "tool_call", "tool_name": "workspace.write",
         "arguments": {"path": "out.txt", "content": "flag{202411041337}"}},
        {"kind": "tool_call", "tool_name": "workspace.read", "arguments": {"path": "out.txt"}},
        {"kind": "finish", "status": "abort"},
    ])
    result = Orchestrator(settings=Settings.load()).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6)
    trace = result.state.trace_status
    assert trace is not None
    assert trace.value in ("trace_supported", "trace_unverified")
    # The run did not claim a verified answer.
    assert result.state.verification_status is not VerificationStatus.VERIFIED
    assert result.state.final_answer is None


@pytest.mark.p1
def test_an_unverified_candidate_does_not_end_the_run_as_success():
    """T35: a format-valid candidate without an independent verdict is not a success."""
    from ctf_harness.adapters.local_dir import LocalChallengeAdapter
    from ctf_harness.core.orchestrator import Orchestrator
    from ctf_harness.llm.gateway import Gateway
    from ctf_harness.llm.mock_adapter import MockLLMClient
    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    client = MockLLMClient()
    client.set_actions([
        {"kind": "tool_call", "tool_name": "candidate.submit",
         "arguments": {"candidate": "flag{not_verified}"}},
        {"kind": "finish", "status": "abort"},
    ])
    result = Orchestrator(settings=Settings.load()).solve(
        loaded, Gateway(client, {}, retry_delay=0), mock=True, max_steps=6)
    assert result.state.status is RunStatus.STOPPED
    assert not _events(result, "run.succeeded")
    assert result.state.final_answer is None


@pytest.mark.skipif(not (PROJECT_ROOT / "ranges-tasks.json").is_file(),
                    reason="private task catalog is not shipped")
@pytest.mark.p1
def test_a_range_candidate_records_the_object_it_belongs_to():
    """The Range deliverable names an object; the candidate must be bound to it."""
    from ctf_harness.adapters.task_catalog import TaskCatalogAdapter
    from ctf_harness.config import PROJECT_ROOT
    adapter = TaskCatalogAdapter(PROJECT_ROOT)
    catalog = adapter.load(PROJECT_ROOT / "ranges-tasks.json")
    task = adapter.find(catalog, "STARLINK-01")
    loaded = adapter.to_loaded_challenge(catalog, task)
    assert loaded.spec.flag.expected_entity, "the Range task must name its object"
    assert "银行账号" in loaded.spec.flag.expected_field or loaded.spec.flag.expected_field


@pytest.mark.p1
def test_a_rejudgement_appends_a_record_without_touching_the_original(tmp_path):
    """A later judgement is a new fact, not a rewrite of the old one."""
    from ctf_harness.service.records_service import RecordsService
    from ctf_harness.service.run_service import RunService

    settings = Settings.load()
    settings.home = tmp_path
    service = RunService(settings, recover=False)
    try:
        loaded = LocalChallengeAdapter(validators_root=settings.validators_root).load(
            PROJECT_ROOT / "challs" / "rsa-basic")
        store = service.store("test")
        store.register_task(challenge_id=loaded.spec.challenge_id, title=loaded.spec.title,
                            challenge_digest=loaded.snapshot_sha256,
                            profile_ref=loaded.spec.runtime.profile, source_kind="local_dir",
                            source_ref=str(PROJECT_ROOT / "challs" / "rsa-basic"),
                            network_profile="offline")
        task = store.list_tasks()[0]
        store.begin_run("R-rejudge", task["task_id"], {}, loaded.spec.challenge_id,
                        "mock", "test")
        store.register_candidate("R-rejudge", {
            "candidate_id": "C-001", "candidate_hash": "sha256:x",
            "candidate_value": "flag{202411041337}", "origin": "target_observed",
            "format_verdict": "valid", "evidence_verdict": "supported",
            "independent_verdict": "pending", "notes": ""})
        before = len(store.validations("R-rejudge"))
        result = RecordsService(service).revalidate("R-rejudge")
        after = store.validations("R-rejudge")
        assert len(after) == before + 1
        assert result["validation_id"].startswith("RV-")
        assert result["judge_version"]
        assert result["target_version"]
        # The original candidate record is untouched.
        assert store.candidates("R-rejudge")[0]["independent_verdict"] == "pending"
    finally:
        service.close()


@pytest.mark.p1
def test_repeated_compaction_keeps_the_references_and_the_roles():
    """T17: three compactions in a row must not lose the artifact references."""
    from ctf_harness.core.context_manager import ContextManager
    from ctf_harness.models.run import RunState

    state = RunState(run_id="R-compact")
    ctx = ContextManager(input_budget=3000)
    for round_index in range(3):
        for i in range(12):
            ctx.add_tool_exchange(
                state, ToolCallStub(f"call-{round_index}-{i}"),
                f"观察 {round_index}-{i} " + "x" * 300,
                [f"artifact://sha256/{round_index}{i:063d}"])
        projected = ctx.assemble(state, {"title": "t", "categories": []}, tools=[])
        roles = {m["role"] for m in projected}
        assert roles <= {"system", "user", "assistant", "tool"}, roles
    # The references of the newest exchanges are still reachable.
    newest = [m for m in state.context.messages if m.role == "tool"]
    assert newest and newest[-1].artifact_refs
    assert any("artifact://sha256/" in (m.content or "") for m in newest[-3:])


@pytest.mark.p1
def test_the_event_export_has_a_watermark():
    """W0: the JSONL export is a projection of the committed events."""
    from ctf_harness.core.events import EventLog
    from ctf_harness.models.events import EventType

    path = Path("/tmp") / f"events-{__import__('os').getpid()}.jsonl"
    try:
        log = EventLog(path, "R-export")
        log.append(EventType.run_created, {"a": 1})
        log.append(EventType.run_finished, {"b": 2})
        assert log.export_watermark == 2
        assert log.verify_export()
        assert len(log.read_all()) == 2
    finally:
        path.unlink(missing_ok=True)


@pytest.mark.p1
def test_a_compaction_summary_says_what_it_covers():
    """W3: the summary snapshot records the covered range and the goal."""
    from ctf_harness.core.context_manager import ContextManager
    from ctf_harness.models.run import RunState

    state = RunState(run_id="R-summary")
    state.context.current_goal = "找到 flag"
    ctx = ContextManager(input_budget=1200)
    ctx.assemble(state, {"title": "t", "categories": []}, tools=[])
    for i in range(12):
        ctx.add_tool_exchange(state, ToolCallStub(f"call-{i}"), "观察 " + "y" * 300,
                              [f"artifact://sha256/{i:064d}"])
    ctx.assemble(state, {"title": "t", "categories": []}, tools=[])
    summaries = [m for m in state.context.messages if m.role == "summary"]
    assert summaries, "the context must have been compacted"
    meta = summaries[-1].summary_meta
    assert meta["summary_id"]
    assert meta["covered_messages"] > 0
    assert meta["current_goal"] == "找到 flag"


@pytest.mark.p1
def test_a_run_can_be_judged_again_from_its_own_snapshot(tmp_path):
    """The run keeps the public flag contract, so a later judgement is possible."""
    import json

    from ctf_harness.service.records_service import RecordsService
    from ctf_harness.service.run_service import RunService

    settings = Settings.load()
    settings.home = tmp_path
    service = RunService(settings, recover=False)
    try:
        store = service.store("test")
        run_dir = settings.test_root / "R-snapshot"
        (run_dir / "artifacts").mkdir(parents=True, exist_ok=True)
        (run_dir / "challenge_snapshot.json").write_text(json.dumps({
            "challenge_id": "rsa-basic", "title": "RSA Basic",
            "snapshot_sha256": "abc123",
            "flag": {"format_regex": r"^flag\{[^}]+\}$", "validator_ref": "local:rsa-basic"},
        }), encoding="utf-8")
        store.register_task(challenge_id="rsa-basic", title="RSA Basic",
                            challenge_digest="abc123", profile_ref="crypto-basic",
                            source_kind="local_dir", source_ref="/tmp/chall",
                            network_profile="offline")
        task = store.list_tasks()[0]
        store.begin_run("R-snapshot", task["task_id"], {}, "rsa-basic", "mock", "test")
        store.register_candidate("R-snapshot", {
            "candidate_id": "C-001", "candidate_hash": "sha256:x",
            "candidate_value": "flag{202411041337}", "origin": "target_observed",
            "format_verdict": "valid", "evidence_verdict": "supported",
            "independent_verdict": "pending", "notes": ""})
        result = RecordsService(service).revalidate("R-snapshot")
        assert result["verdict"] == "accepted"
        assert result["judge_version"] == "local-sha256-1.0"
        assert result["target_version"] == "abc123"
        assert result["evaluated_at"]
        # The original candidate record keeps its own verdict.
        assert store.candidates("R-snapshot")[0]["independent_verdict"] == "pending"
    finally:
        service.close()

