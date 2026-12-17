"""End-to-end checks for automatic experience injection and feedback."""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.evolution.auto_reflect import (
    auto_reflect_run,
    is_learning_run,
    schedule_auto_reflection,
)
from ctf_harness.evolution.experience_pipeline import ExperiencePipeline
from ctf_harness.knowledge.manager import KnowledgeManager, KnowledgeSnippet
from ctf_harness.llm.gateway import Gateway
from ctf_harness.llm.mock_adapter import MockLLMClient
from ctf_harness.models.events import EventType
from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.retrieval.chunking import document_id_for
from ctf_harness.retrieval.router import RetrievalRouter


LESSON_FILE = """---
source: "自动经验沉淀"
version: "1.0"
category: web
scene: web-sqli
generated_by: "ctf-harness experience promote"
---

# 场景经验：web-sqli

检索词：sql syntax error report web request

## L-aaaaaaaaaaaa

- 线索（可观察）：HTTP 500 且页面出现 SQL syntax error
- 经验：数据库报错原文直接回显时，可以用报错回显确认注入点和字段位置
- 下一步（可执行）：用 web.request 给参数加一个引号并读取错误片段
- 类型：手法
- 支持：2 个独立题目
- 置信度：0.80
- 版本：v1
- 检索词：sql syntax error

## L-bbbbbbbbbbbb

- 线索（可观察）：HTTP 403 且响应头 X-Powered-By 显示服务端版本
- 经验：固定响应头可以缩小框架与版本范围，但版本号本身不是漏洞证明
- 下一步（可执行）：用 web.request 读取响应头并记录版本，再查 knowledge.lookup
- 类型：验证
- 支持：2 个独立题目
- 置信度：0.75
- 版本：v1
- 检索词：x-powered-by version
"""


GOOD_LESSON = {
    "lessons": [{
        "scene": "web-sqli",
        "type": "pitfall",
        "cue": "响应是 HTTP 500，页面里出现 SQL syntax error",
        "lesson": "数据库错误被目标直接回显时，可以据此判断输入进入了 SQL 语句",
        "next_step": "用 web.request 给参数加一个引号并读取错误片段",
        "confidence": 0.7,
    }]
}

GOOD_ID = "L-11111111aaaa"
GOOD_COPY_ID = "L-11111111bbbb"
MEMBER_ID = "L-22222222aaaa"
SINGLE_ID = "L-22222222bbbb"
BAD_ID = "L-33333333aaaa"
BAD_CUE = "HTTP 200 且响应正文中出现 root:x:0:0 的 passwd 内容"
BAD_LESSON = "目标把路径参数直接拼进文件读取，可以用目录遍历读取本地文件"
BAD_NEXT = "用 web.request 请求 ?file=../../etc/passwd 并读取响应"


def _project(tmp_path: Path) -> Settings:
    root = tmp_path / "project"
    home = tmp_path / "home"
    for name, tags, keywords in (
        ("web-sqli", "[web, sqli]", "[sql, 注入]"),
        ("web-lfi", "[web, lfi]", "[file, 路径]"),
        ("web-ssti", "[web, ssti]", "[template, 模板]"),
    ):
        skill = root / "skill_registry" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.yaml").write_text(
            f"name: {name}\nversion: '1.0'\nstatus: active\ntags: {tags}\n"
            f"matchers:\n  keywords: {keywords}\n",
            encoding="utf-8",
        )
    settings = Settings.load(root=root, home=home)
    settings.policy = {
        "experience": {
            "auto_reflect": True,
            "max_injected_per_run": 3,
            "max_supplement_searches": 4,
        },
    }
    settings.retrieval = {
        "corpora": {
            "seed_corpus": "knowledge",
            "experience_corpus": "indexes/experience_corpus",
        },
        "offline_corpora": ["experience_corpus"],
        "enabled_layers": {"fts": True},
        "chunk": {"size": 800},
        "fts": {"db_path": "indexes/fts.sqlite"},
        "top_k": 8,
    }
    return settings


def _seed_run(
    store,
    run_id: str,
    challenge_id: str,
    *,
    status: str = "SUCCEEDED",
    verification: str = "VERIFIED",
    injected: list[str] | None = None,
    interaction: str | None = None,
) -> str:
    task_id = store.register_task(
        challenge_id=challenge_id,
        title=f"challenge {challenge_id}",
        challenge_digest=f"digest-{challenge_id}",
        profile_ref="base",
        source_kind="local_dir",
        source_ref="tests",
        network_profile="offline",
    )
    store.begin_run(
        run_id, task_id, {"effective_config": {"digest": ""}},
        challenge_id, "qwen3-14b", "real_model",
    )
    store.append_event(
        run_id, EventType.tool_completed,
        {
            "tool_call_id": f"call-{run_id}",
            "tool": "web.request",
            "status": "ok",
            "summary": "HTTP 500 SQL syntax error returned from the target",
        },
    )
    if injected:
        store.append_event(
            run_id, EventType.experience_injected,
            {"lesson_ids": list(injected), "sources": [], "phase": "prepare"},
        )
    store.save_snapshot(
        run_id, status=status, verification_status=verification,
        **({"interaction": interaction} if interaction else {}),
    )
    store.release_writer(run_id)
    return task_id


def _record(
    lesson_id: str,
    *,
    scene: str = "web-sqli",
    lesson_type: str = "technique",
    cue: str = "HTTP 500 且页面出现 SQL syntax error",
    lesson: str = "数据库报错原文直接回显时，可以用报错回显确认注入点和字段位置",
    next_step: str = "用 web.request 给参数加一个引号并读取错误片段",
    challenges: list[str] | None = None,
    runs: list[str] | None = None,
    tasks: list[str] | None = None,
    evidence: list[str] | None = None,
    **extra,
) -> dict:
    record = {
        "lesson_id": lesson_id,
        "scene": scene,
        "type": lesson_type,
        "cue": cue,
        "lesson": lesson,
        "next_step": next_step,
        "origin": "failure",
        "confidence": 0.75,
        "evidence": list(evidence or []),
        "runs": list(runs or []),
        "tasks": list(tasks or []),
        "challenges": list(challenges or []),
        "status": "active",
        "lesson_version": 1,
        "promoted": False,
        "base_confidence": 0.75,
    }
    record.update(extra)
    return record


def test_experience_blocks_are_chunked_separately_and_raw_archives_are_offline(tmp_path: Path):
    settings = _project(tmp_path)
    knowledge = settings.project_root / "knowledge" / "web" / "lessons-web-sqli.md"
    knowledge.parent.mkdir(parents=True)
    knowledge.write_text(LESSON_FILE, encoding="utf-8")
    raw = settings.indexes_root / "experience_corpus" / "R-raw.md"
    raw.parent.mkdir(parents=True)
    raw.write_text("# raw archive\n\nRAWTRANSCRIPTSECRET\n", encoding="utf-8")

    router = RetrievalRouter(settings)
    router.index_all()

    assert router.fts.search("RAWTRANSCRIPTSECRET", corpus="experience_corpus") == []
    assert router.fts.search("RAWTRANSCRIPTSECRET", corpus="seed_corpus") == []
    doc_id = document_id_for("web/lessons-web-sqli.md")
    chunks = router.fts.document_chunks(doc_id)
    lesson_chunks = [chunk for chunk in chunks
                     if any(part.startswith("L-") for part in chunk["heading_path"])]
    assert len(lesson_chunks) == 2
    assert "SQL syntax error" in lesson_chunks[0]["text"]
    assert "X-Powered-By" not in lesson_chunks[0]["text"]
    assert "X-Powered-By" in lesson_chunks[1]["text"]

    manager = KnowledgeManager(settings, retrieval_router=router)
    matches = manager.retrieve_experiences(
        "HTTP 500 SQL syntax error", scenes=["web-sqli"], limit=2)
    assert matches
    assert matches[0].lesson_id == "L-aaaaaaaaaaaa"
    assert matches[0].kind == "experience"
    assert matches[0].document_id == doc_id
    excluded = manager.retrieve_experiences(
        "HTTP 500 SQL syntax error", scenes=["web-sqli"], limit=2,
        exclude=["L-aaaaaaaaaaaa"])
    assert all(item.lesson_id != "L-aaaaaaaaaaaa" for item in excluded)
    assert matches[0].text.startswith("## L-aaaaaaaaaaaa")

    lookup = manager.lookup("SQL syntax error", top_k=3)
    assert any(item.lesson_id == "L-aaaaaaaaaaaa" for item in lookup)


def test_cleanup_feedback_effectiveness_and_pending_review(tmp_path: Path):
    settings = _project(tmp_path)
    store = settings.open_store(test=False)
    pipeline = ExperiencePipeline(settings, store=store)
    try:
        t1 = _seed_run(store, "R-1", "XBEN-001-24", injected=[GOOD_ID])
        t2 = _seed_run(
            store, "R-2", "XBEN-002-24", status="EXHAUSTED",
            verification="NOT_CHECKED", injected=[GOOD_ID])
        t3 = _seed_run(
            store, "R-3", "XBEN-003-24", status="FAILED",
            verification="NOT_CHECKED", injected=[GOOD_ID])
        _seed_run(store, "R-4", "XBEN-004-24")

        good = _record(
            GOOD_ID, challenges=["XBEN-001-24", "XBEN-002-24"],
            runs=["R-1", "R-2"], tasks=[t1, t2])
        duplicate = _record(
            GOOD_COPY_ID, lesson_type="workflow",
            runs=["R-1", "R-2"], tasks=[t1, t2])
        member = _record(
            MEMBER_ID, cue="HTTP 403 且响应头 X-Powered-By 显示服务端版本",
            lesson="固定响应头可以缩小框架与版本范围，但不能单独证明存在漏洞",
            next_step="用 web.request 读取响应头并记录版本，再查 knowledge.lookup",
            challenges=["XBEN-001-24"], runs=["R-1"], tasks=[t1])
        single_member = _record(
            SINGLE_ID, cue=member["cue"], lesson=member["lesson"],
            next_step=member["next_step"], challenges=["XBEN-001-24"],
            consolidated=True, members=[MEMBER_ID])
        unsound = _record(
            "L-f4e8b936d594", scene="workflow", lesson_type="verification",
            cue="准备提交的候选串，和目标自己返回的响应正文",
            lesson="候选串必须与目标返回内容逐字一致；目标只是回显了自己注入的载荷时，那不是答案",
            next_step="提交前用 artifact.read 定位包含候选串的响应片段",
            challenges=["XBEN-001-24", "XBEN-002-24"],
            runs=["R-1", "R-2"], tasks=[t1, t2])
        # Write the legacy pool directly: old pipelines persisted single-member
        # consolidated copies and cross-type duplicates as-is.
        pipeline.candidate_path.parent.mkdir(parents=True, exist_ok=True)
        pipeline.candidate_path.write_text(
            "".join(json.dumps(record, ensure_ascii=False) + "\n"
                    for record in [good, duplicate, member, single_member, unsound]),
            encoding="utf-8",
        )

        result = pipeline.cleanup(min_support=2, min_confidence=0.6)
        removed_reasons = {item["reason"] for item in result["removed"]}
        assert "unsound_legacy_fallback" in removed_reasons
        assert "single_member_consolidated" in removed_reasons
        rows = pipeline.lessons()
        assert len(rows) == 1
        assert "SQL syntax error" in rows[0]["cue"]
        report = pipeline.audit()
        assert report["ok"], report["issues"]
        assert "tombstones" not in report and "purgeable" not in report
        remaining = pipeline.load_candidates()
        assert not any(record["lesson_id"] == "L-f4e8b936d594" for record in remaining)
        duplicate_record = next(r for r in remaining if r["lesson_id"] == GOOD_ID)
        assert set(duplicate_record["challenges"]) == {"XBEN-001-24", "XBEN-002-24"}

        effectiveness = pipeline.effectiveness(store)
        assert effectiveness["matched"]["runs"] == 3
        assert effectiveness["matched"]["verified"] == 1
        assert effectiveness["unmatched"]["runs"] == 1
        assert effectiveness["unmatched"]["verified"] == 1

        assert pipeline.record_feedback("R-1", store=store, rebuild=False)["lessons"] == [GOOD_ID]
        assert pipeline.record_feedback("R-2", store=store, rebuild=False)["lessons"] == [GOOD_ID]
        assert pipeline.record_feedback("R-3", store=store, rebuild=False)["lessons"] == [GOOD_ID]
        assert pipeline.record_feedback("R-1", store=store, rebuild=False)["lessons"] == []
        feedback_record = next(
            r for r in pipeline.load_candidates() if r["lesson_id"] == GOOD_ID)
        assert feedback_record["usage_count"] == 3
        assert feedback_record["success_count"] == 1
        assert feedback_record["failure_count"] == 2
        assert feedback_record["review_status"] == "pending_review"

        # Pending review stops promotion/injection but keeps the candidate.
        assert pipeline.promote(min_support=2, min_confidence=0.6) == []
        assert pipeline.lessons() == []
        assert any(record["lesson_id"] == GOOD_ID
                   for record in pipeline.load_candidates())

        # A later verified success restores the experience.
        _seed_run(store, "R-5", "XBEN-005-24", injected=[GOOD_ID])
        assert pipeline.record_feedback("R-5", store=store)["lessons"] == [GOOD_ID]
        recovered = next(
            record for record in pipeline.load_candidates()
            if record["lesson_id"] == GOOD_ID)
        assert recovered["success_count"] == 2
        assert recovered["review_status"] == "active"
        assert any(row["lesson_id"] == GOOD_ID for row in pipeline.lessons())
    finally:
        pipeline.close()


def test_persistent_failure_is_quarantined_but_never_deleted(tmp_path: Path):
    settings = _project(tmp_path)
    store = settings.open_store(test=False)
    pipeline = ExperiencePipeline(settings, store=store)
    try:
        good = _record(
            GOOD_ID, challenges=["XBEN-101-24", "XBEN-102-24"],
            runs=["R-src-1", "R-src-2"])
        bad = _record(
            BAD_ID, scene="web-lfi", cue=BAD_CUE, lesson=BAD_LESSON,
            next_step=BAD_NEXT, challenges=["XBEN-103-24", "XBEN-104-24"],
            runs=["R-src-3", "R-src-4"])
        pipeline.save_candidates([good, bad])
        promoted = pipeline.promote(min_support=2, min_confidence=0.6)
        assert {row["lesson_id"] for row in promoted} == {GOOD_ID, BAD_ID}
        assert {row["lesson_id"] for row in pipeline.lessons()} == {GOOD_ID, BAD_ID}

        _seed_run(
            store, "R-fail-1", "XBEN-105-24", status="FAILED",
            verification="NOT_CHECKED", injected=[BAD_ID])
        first = pipeline.record_feedback("R-fail-1", store=store, rebuild=False)
        assert first["lessons"] == [BAD_ID]
        bad_after_one = next(
            record for record in pipeline.load_candidates()
            if record["lesson_id"] == BAD_ID)
        assert bad_after_one["failure_count"] == 1
        assert bad_after_one["review_status"] == "active"

        _seed_run(
            store, "R-fail-2", "XBEN-106-24", status="FAILED",
            verification="NOT_CHECKED", injected=[BAD_ID])
        second = pipeline.record_feedback("R-fail-2", store=store, rebuild=False)
        assert second["lessons"] == [BAD_ID]
        bad_after_two = next(
            record for record in pipeline.load_candidates()
            if record["lesson_id"] == BAD_ID)
        assert bad_after_two["failure_count"] == 2
        assert bad_after_two["review_status"] == "pending_review"

        pipeline.promote(min_support=2, min_confidence=0.6)
        assert {record["lesson_id"] for record in pipeline.load_candidates()} == {
            GOOD_ID, BAD_ID}
        assert [row["lesson_id"] for row in pipeline.lessons()] == [GOOD_ID]
        report = pipeline.audit()
        assert report["ok"], report["issues"]

        # Re-learning the same statement while it is quarantined does not
        # create a second active copy, and the original record stays present.
        _seed_run(
            store, "R-relearn", "XBEN-107-24", status="STOPPED",
            verification="NOT_CHECKED")
        pipeline.gateway = _TextGateway(json.dumps({"lessons": [{
            "scene": "web-lfi",
            "type": "technique",
            "cue": "HTTP 200 且响应正文中出现 root:x:0:0 的 passwd 文件内容",
            "lesson": BAD_LESSON,
            "next_step": BAD_NEXT,
            "confidence": 0.8,
        }]}, ensure_ascii=False))
        assert pipeline.propose("R-relearn") == []
        candidates = {
            record["lesson_id"]: record for record in pipeline.load_candidates()}
        assert set(candidates) == {GOOD_ID, BAD_ID}
        assert candidates[BAD_ID]["review_status"] == "pending_review"
    finally:
        pipeline.close()


def test_auto_reflection_quarantines_failed_experience_without_deleting(tmp_path: Path):
    settings = _project(tmp_path)
    store = settings.open_store(test=False)
    pipeline = ExperiencePipeline(settings, store=store)
    try:
        good = _record(
            GOOD_ID, challenges=["XBEN-401-24", "XBEN-402-24"])
        bad = _record(
            BAD_ID, scene="web-lfi", cue=BAD_CUE, lesson=BAD_LESSON,
            next_step=BAD_NEXT, challenges=["XBEN-403-24", "XBEN-404-24"],
            usage_count=1, success_count=0, failure_count=1,
            review_status="active")
        pipeline.save_candidates([good, bad])
        pipeline.promote(min_support=2, min_confidence=0.6)
        _seed_run(
            store, "R-auto-fail", "XBEN-405-24", status="FAILED",
            verification="NOT_CHECKED", injected=[BAD_ID])
    finally:
        pipeline.close()

    result = auto_reflect_run(
        settings, "R-auto-fail",
        gateway=_TextGateway(json.dumps({"lessons": []})))
    assert result["ok"], result
    assert "purged" not in result

    check = ExperiencePipeline(settings)
    try:
        candidates = {
            record["lesson_id"]: record for record in check.load_candidates()}
        assert set(candidates) == {GOOD_ID, BAD_ID}
        assert candidates[BAD_ID]["failure_count"] == 2
        assert candidates[BAD_ID]["review_status"] == "pending_review"
        rows = check.lessons()
        assert any(row["lesson_id"] == GOOD_ID for row in rows)
        assert all(row["lesson_id"] != BAD_ID for row in rows)
        report = check.audit()
        assert report["ok"], report["issues"]
    finally:
        check.close()


class _TextGateway:
    def __init__(self, text: str):
        self.text = text
        self.calls = 0

    def generate(self, messages, tools, sampling=None, **kwargs):
        self.calls += 1
        return SimpleNamespace(text=self.text)


def test_auto_reflection_is_idempotent_and_gated_to_real_autonomous_runs(tmp_path: Path):
    settings = _project(tmp_path)
    store = settings.open_store(test=False)
    try:
        _seed_run(
            store, "R-real", "XBEN-010-24", status="STOPPED",
            verification="NOT_CHECKED")
        _seed_run(
            store, "R-assisted", "XBEN-011-24", status="STOPPED",
            verification="NOT_CHECKED", interaction="assisted")
        learnable, _ = is_learning_run(store, "R-real")
        assert learnable
        assisted, reason = is_learning_run(store, "R-assisted")
        assert not assisted and "interaction" in reason

        test_store = settings.open_store(test=True)
        try:
            test_store.begin_run("R-mock", None, {}, "XBEN-012-24", "mock", "test")
            test_store.save_snapshot(
                "R-mock", status="STOPPED", verification_status="NOT_CHECKED")
            test_store.release_writer("R-mock")
            mock_ok, reason = is_learning_run(test_store, "R-mock")
            assert not mock_ok and "execution_origin" in reason
        finally:
            test_store.close()

        gateway = _TextGateway(json.dumps(GOOD_LESSON, ensure_ascii=False))
        first = auto_reflect_run(
            settings, "R-real", gateway=gateway, promote=False)
        assert first["ok"] and first["lesson_count"] == 1
        before = (settings.indexes_root / "experience_candidates"
                  / "lessons.jsonl").read_text(encoding="utf-8")
        calls = gateway.calls
        second = auto_reflect_run(
            settings, "R-real", gateway=gateway, promote=False)
        assert second["ok"] and second["lessons"] == []
        assert gateway.calls == calls, "an unchanged run is not reflected twice"
        after = (settings.indexes_root / "experience_candidates"
                 / "lessons.jsonl").read_text(encoding="utf-8")
        assert after == before

        skipped = auto_reflect_run(
            settings, "R-assisted", gateway=gateway, promote=False)
        assert skipped.get("skipped") is True
    finally:
        store.close()


def test_auto_reflection_failure_is_isolated_from_the_run(tmp_path: Path):
    settings = _project(tmp_path)
    store = settings.open_store(test=False)
    try:
        _seed_run(store, "R-broken", "XBEN-020-24")
    finally:
        store.close()
    candidate_path = settings.indexes_root / "experience_candidates" / "lessons.jsonl"
    candidate_path.mkdir(parents=True)
    gateway = _TextGateway(json.dumps(GOOD_LESSON, ensure_ascii=False))
    result = auto_reflect_run(settings, "R-broken", gateway=gateway, promote=False)
    assert result["ok"] is False
    error_file = settings.indexes_root / "experience_candidates" / "auto_reflect_errors.jsonl"
    assert error_file.exists()
    assert "R-broken" in error_file.read_text(encoding="utf-8")


def test_background_auto_reflection_processes_a_terminal_run(tmp_path: Path):
    settings = _project(tmp_path)
    store = settings.open_store(test=False)
    try:
        _seed_run(
            store, "R-bg", "XBEN-030-24", status="STOPPED",
            verification="NOT_CHECKED")
    finally:
        store.close()
    thread = schedule_auto_reflection(settings, "R-bg", promote=False)
    assert thread is not None
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert "R-bg" in json.loads(
        (settings.indexes_root / "experience_candidates"
         / "processed_runs.json").read_text(encoding="utf-8"))


def test_background_reflection_does_not_load_dotenv_into_the_process(
    tmp_path: Path, monkeypatch,
):
    settings = _project(tmp_path)
    (settings.project_root / ".env").write_text(
        "CTF_HARNESS_DOTENV_SENTINEL=leak\n", encoding="utf-8")
    store = settings.open_store(test=False)
    try:
        _seed_run(
            store, "R-dotenv", "XBEN-031-24", status="STOPPED",
            verification="NOT_CHECKED")
    finally:
        store.close()
    monkeypatch.delenv("CTF_HARNESS_DOTENV_SENTINEL", raising=False)
    thread = schedule_auto_reflection(settings, "R-dotenv", promote=False)
    assert thread is not None
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert "CTF_HARNESS_DOTENV_SENTINEL" not in os.environ


class _StubKnowledgeManager(KnowledgeManager):
    def __init__(self, settings, batches):
        super().__init__(settings)
        self.batches = list(batches)
        self.calls: list[dict] = []

    def catalog_for_task(self, loaded, selected_skills=None, query=None, max_snippets=8):
        return []

    def retrieve_experiences(self, query, *, scenes=None, limit=3, exclude=None):
        self.calls.append({
            "query": query,
            "scenes": list(scenes or []),
            "limit": limit,
            "exclude": list(exclude or []),
        })
        if not self.batches:
            return []
        return list(self.batches.pop(0))


def _experience(index: int) -> KnowledgeSnippet:
    lesson_id = f"L-{index:012x}"
    return KnowledgeSnippet(
        source="knowledge/web/lessons-web-sqli.md",
        text=(f"## {lesson_id}\n\n- 线索（可观察）：HTTP 500 SQL syntax error\n"
              "- 经验：报错回显可用于确认注入点\n"
              "- 下一步（可执行）：用 web.request 给参数加一个引号"),
        score=1.0,
        title=f"web-sqli · {lesson_id}",
        lesson_id=lesson_id,
        kind="experience",
    )


def _mock_gateway() -> Gateway:
    client = MockLLMClient(
        PROJECT_ROOT / "tests" / "fixtures" / "mock_rsa_sequence.jsonl")
    return Gateway(client, {}, retry_delay=0)


def _mock_orchestrator(knowledge_manager: KnowledgeManager) -> Orchestrator:
    settings = Settings.load()
    settings.policy = {
        **settings.policy,
        "experience": {
            "auto_reflect": True,
            "max_injected_per_run": 3,
            "max_supplement_searches": 4,
        },
    }
    return Orchestrator(settings=settings, knowledge_manager=knowledge_manager)


def test_orchestrator_injects_experiences_with_a_run_total_cap():
    settings = Settings.load()
    manager = _StubKnowledgeManager(
        settings, [[_experience(index) for index in range(1, 7)]])
    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    orchestrator = _mock_orchestrator(manager)
    result = orchestrator.solve(
        loaded, _mock_gateway(), mock=True, max_steps=2)

    events = [event for event in result.events
              if event.event_type == EventType.experience_injected]
    assert len(events) == 1
    lesson_ids = events[0].data["lesson_ids"]
    assert len(lesson_ids) == 3
    assert len(set(lesson_ids)) == 3
    reference_messages = [
        message for message in result.state.context.messages
        if message.content.startswith("[参考资料 ")
    ]
    assert len(reference_messages) == 3
    assert manager.calls[0]["limit"] == 3


def test_orchestrator_supplements_on_an_observation_without_reinjecting():
    settings = Settings.load()
    manager = _StubKnowledgeManager(settings, [
        [_experience(1)],
        [_experience(1), _experience(2), _experience(3)],
    ])
    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    orchestrator = _mock_orchestrator(manager)
    result = orchestrator.solve(
        loaded, _mock_gateway(), mock=True, max_steps=6)

    events = [event for event in result.events
              if event.event_type == EventType.experience_injected]
    assert [event.data["phase"] for event in events] == ["prepare", "observation"]
    injected = [lesson_id for event in events for lesson_id in event.data["lesson_ids"]]
    assert injected == ["L-000000000001", "L-000000000002"]
    assert len(manager.calls) >= 2
    assert manager.calls[1]["limit"] == 1
    assert "L-000000000001" in manager.calls[1]["exclude"]
