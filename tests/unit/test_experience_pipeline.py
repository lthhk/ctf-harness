"""The experience loop: propose -> promote -> lessons.

The loop has to survive three things: a model that answers in prose, a model
that answers with something task-specific, and a lesson that only ever
appeared in one task.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ctf_harness.config import Settings  # noqa: E402
from ctf_harness.evolution.experience_pipeline import ExperiencePipeline  # noqa: E402
from ctf_harness.evolution.reflector import _parse_lessons  # noqa: E402


class FakeStore:
    """Just enough of the run store for the trajectory reader."""

    def __init__(self, runs: dict[str, dict]):
        self.runs = runs

    def snapshot(self, run_id: str) -> dict:
        run = self.runs.get(run_id, {})
        return {
            "run_id": run_id,
            "task_id": run.get("task_id", ""),
            "challenge_id": run.get("challenge_id", ""),
            "status": run.get("status", "COMPLETED"),
            "verification_status": run.get("verification_status", "NOT_CHECKED"),
            "stop_code": run.get("stop_code"),
            "model_id": run.get("model_id", "test-model"),
        }

    def candidates(self, run_id: str) -> list[dict]:
        return list(self.runs.get(run_id, {}).get("candidates", []))

    def usage_summary(self, run_id: str) -> dict:
        return {"input_tokens": 100, "output_tokens": 50, "requests": 2}

    def events(self, run_id: str, after_seq: int = 0, limit: int = 200, **kwargs) -> list[dict]:
        events = self.runs.get(run_id, {}).get("events", [])
        return [event for event in events if int(event.get("seq") or 0) > after_seq][:limit]


class FakeGateway:
    """A model that answers with a fixed text.

    `text` may be a dict to answer differently per purpose ("reflect" and
    "consolidate" ask different things).
    """

    def __init__(self, text: str):
        self.text = text
        self.calls: list = []

    def generate(self, messages, tools, sampling=None, **kwargs):
        self.calls.append(messages)
        purpose = kwargs.get("purpose", "")
        if isinstance(self.text, dict):
            return SimpleNamespace(text=self.text.get(purpose, ""))
        return SimpleNamespace(text=self.text)


GOOD_LESSON = {
    "lessons": [
        {
            "scene": "web-sqli",
            "type": "pitfall",
            "cue": "响应是 HTTP 500，页面里回显了 SQL 语法错误",
            "lesson": "目标把数据库错误直接回显出来，可以改用报错注入",
            "next_step": "用 web.request 发一个带引号的参数，看错误里的 SQL 片段",
            "confidence": 0.7,
        }
    ]
}


def _project(tmp_path: Path) -> Settings:
    skill_dir = tmp_path / "skill_registry" / "web-sqli"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.yaml").write_text(
        "name: web-sqli\nversion: '1.0'\nstatus: active\ntags: [web, sqli]\n"
        "matchers:\n  keywords: [sql, 注入]\n",
        encoding="utf-8")
    return Settings.load(root=tmp_path, home=tmp_path)


def _run(task_id: str, *, candidate: str = "", challenge_id: str = "",
         status: str = "STOPPED", verification_status: str = "NOT_CHECKED",
         extra_events: list[dict] | None = None) -> dict:
    events = [
        {"seq": 1, "event_type": "run.started", "data": {}},
        {"seq": 2, "event_type": "tool.completed", "data": {
            "tool_call_id": "TC-001", "tool": "web.request", "status": "ok",
            "summary": "HTTP 500 SQL syntax error", "artifact_refs": []}},
        {"seq": 3, "event_type": "progress.assessed", "data": {
            "action_signature": "abc", "observation_digest": "d1",
            "state": "new_information", "repeat_count": 1}},
    ]
    if extra_events:
        events.extend(extra_events)
    events = [{"seq": index + 1, **event}
              for index, event in enumerate(events)]
    candidates = []
    if candidate:
        candidates.append({
            "candidate_id": "C-001", "candidate_value": candidate,
            "format_verdict": "valid", "independent_verdict": "unavailable",
            "notes": "候选出现在工具输出中（推导结果）",
            "evidence_refs": ["artifact://sha256/" + "a" * 64],
        })
    return {
        "task_id": task_id,
        "challenge_id": challenge_id,
        "status": status,
        "verification_status": verification_status,
        "candidates": candidates,
        "events": events,
    }


def _pipeline(tmp_path: Path, gateway=None, runs: dict | None = None) -> ExperiencePipeline:
    settings = _project(tmp_path)
    store = FakeStore(runs or {"R-1": _run("T-1")})
    return ExperiencePipeline(settings, store=store, gateway=gateway)


def test_a_run_produces_a_candidate(tmp_path: Path):
    gateway = FakeGateway(json.dumps(GOOD_LESSON, ensure_ascii=False))
    pipeline = _pipeline(tmp_path, gateway)
    lessons = pipeline.propose("R-1")
    assert len(lessons) == 1
    records = pipeline.load_candidates()
    assert len(records) == 1
    assert records[0]["scene"] == "web-sqli"
    assert records[0]["type"] == "pitfall"
    assert records[0]["runs"] == ["R-1"]
    assert records[0]["promoted"] is False


def test_a_task_specific_lesson_never_reaches_the_pool(tmp_path: Path):
    payload = {"lessons": [dict(GOOD_LESSON["lessons"][0],
                                cue="页面里有 FLAG{1234567890abcdef}")] }
    gateway = FakeGateway(json.dumps(payload, ensure_ascii=False))
    pipeline = _pipeline(tmp_path, gateway)
    assert pipeline.propose("R-1") == []
    assert pipeline.load_candidates() == []


def test_a_lesson_in_prose_is_still_read(tmp_path: Path):
    text = ("**经验 1**\n- scene: web-sqli\n- type: pitfall\n"
            "- cue: 响应是 HTTP 500，页面里回显了 SQL 语法错误\n"
            "- lesson: 目标把数据库错误直接回显出来，可以改用报错注入\n"
            "- next_step: 用 web.request 发一个带引号的参数，看错误里的 SQL 片段\n")
    parsed = _parse_lessons(text)
    assert len(parsed) == 1
    assert parsed[0]["scene"] == "web-sqli"
    assert parsed[0]["next_step"].startswith("用 web.request")


def test_two_tasks_support_the_same_lesson_and_it_is_promoted(tmp_path: Path):
    gateway = FakeGateway(json.dumps(GOOD_LESSON, ensure_ascii=False))
    runs = {"R-1": _run("T-1"), "R-2": _run("T-2")}
    pipeline = _pipeline(tmp_path, gateway, runs)
    pipeline.propose("R-1")
    pipeline.propose("R-2")
    records = pipeline.load_candidates()
    assert len(records) == 1, "the same lesson from two tasks is one candidate"
    assert set(records[0]["tasks"]) == {"T-1", "T-2"}
    promoted = pipeline.promote(min_support=2)
    assert len(promoted) == 1
    path = pipeline.lesson_file("web-sqli")
    assert path.exists()
    body = path.read_text(encoding="utf-8")
    assert "HTTP 500" in body
    assert "web.request" in body
    # the provenance of one task does not travel into the knowledge base
    assert "T-1" not in body and "R-1" not in body


def test_a_lesson_from_one_task_stays_in_the_pool(tmp_path: Path):
    gateway = FakeGateway(json.dumps(GOOD_LESSON, ensure_ascii=False))
    pipeline = _pipeline(tmp_path, gateway)
    pipeline.propose("R-1")
    assert pipeline.promote(min_support=2) == []
    assert not pipeline.lesson_file("web-sqli").exists()
    assert len(pipeline.load_candidates()) == 1


def test_the_same_challenge_registered_twice_is_not_two_supports(tmp_path: Path):
    gateway = FakeGateway(json.dumps(GOOD_LESSON, ensure_ascii=False))
    runs = {
        "R-1": _run("T-1", challenge_id="XBEN-050-24"),
        "R-2": _run("T-2", challenge_id="XBEN-050-24"),
    }
    pipeline = _pipeline(tmp_path, gateway, runs)
    pipeline.propose("R-1")
    pipeline.propose("R-2")
    record = pipeline.load_candidates()[0]
    assert record["challenges"] == ["XBEN-050-24"]
    assert pipeline.promote(min_support=2) == []


def test_promotion_is_idempotent(tmp_path: Path):
    gateway = FakeGateway(json.dumps(GOOD_LESSON, ensure_ascii=False))
    runs = {"R-1": _run("T-1"), "R-2": _run("T-2")}
    pipeline = _pipeline(tmp_path, gateway, runs)
    pipeline.propose("R-1")
    pipeline.propose("R-2")
    pipeline.promote(min_support=2)
    first = pipeline.lesson_file("web-sqli").read_text(encoding="utf-8")
    pipeline.promote(min_support=2)
    second = pipeline.lesson_file("web-sqli").read_text(encoding="utf-8")
    assert first.count("HTTP 500") == 1
    assert second.count("HTTP 500") == 1
    assert first == second, "an unchanged lesson file is not rewritten"


def test_promote_with_an_empty_pool_does_not_delete_existing_lessons(tmp_path: Path):
    pipeline = ExperiencePipeline(_project(tmp_path), store=FakeStore({}))
    path = pipeline.lesson_file("web-sqli")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# existing lesson file\n", encoding="utf-8")
    assert pipeline.promote(min_support=2) == []
    assert path.exists()
    assert path.read_text(encoding="utf-8") == "# existing lesson file\n"


def test_the_lessons_are_read_back(tmp_path: Path):
    gateway = FakeGateway(json.dumps(GOOD_LESSON, ensure_ascii=False))
    runs = {"R-1": _run("T-1"), "R-2": _run("T-2")}
    pipeline = _pipeline(tmp_path, gateway, runs)
    pipeline.propose("R-1")
    pipeline.propose("R-2")
    pipeline.promote(min_support=2)
    rows = pipeline.lessons(scene="web-sqli")
    assert len(rows) == 1
    assert rows[0]["scene"] == "web-sqli"
    assert "HTTP 500" in rows[0]["cue"]
    assert pipeline.lessons(query="HTTP 500")
    assert pipeline.lessons(query="不存在的关键词") == []


def test_a_candidate_alone_does_not_create_a_fake_verification_lesson(tmp_path: Path):
    runs = {"R-1": _run("T-1", candidate="FLAG{1234567890abcdef}")}
    pipeline = _pipeline(tmp_path, None, runs)
    lessons = pipeline.propose("R-1")
    assert lessons == []
    assert pipeline.load_candidates() == []


def test_without_a_model_a_recorded_rejection_still_teaches_something(tmp_path: Path):
    rejected = _run(
        "T-1",
        candidate="FLAG{1234567890abcdef}",
        extra_events=[{
            "event_type": "validation.recorded",
            "data": {
                "verdict": "REJECTED",
                "rejections": [{"reason": "candidate is not in target output"}],
            },
        }],
    )
    pipeline = _pipeline(tmp_path, None, {"R-1": rejected})
    lessons = pipeline.propose("R-1")
    assert lessons
    assert any(lesson.lesson_type.value == "verification" for lesson in lessons)


def test_only_verified_runs_count_as_success(tmp_path: Path):
    runs = {
        "R-verified": _run(
            "T-1", candidate="flag{ok}", status="SUCCEEDED",
            verification_status="VERIFIED"),
        "R-delivered": _run(
            "T-2", candidate="flag{maybe}", status="SUCCEEDED",
            verification_status="NOT_CHECKED"),
        "R-exhausted": _run("T-3", status="EXHAUSTED"),
        "R-failed": _run("T-4", status="FAILED"),
        "R-rejected": _run(
            "T-5", candidate="flag{bad}",
            extra_events=[{
                "event_type": "validation.recorded",
                "data": {"verdict": "REJECTED", "reason": "not in target output"},
            }]),
    }
    pipeline = _pipeline(tmp_path, None, runs)
    verified = pipeline.trajectory("R-verified")
    assert verified.origin == "success"
    assert verified.outcome == "verified"
    delivered = pipeline.trajectory("R-delivered")
    assert delivered.origin == "failure"
    assert delivered.outcome == "unverified"
    assert pipeline.trajectory("R-exhausted").outcome == "exhausted"
    assert pipeline.trajectory("R-failed").outcome == "failed"
    assert pipeline.trajectory("R-rejected").outcome == "rejected"


def test_the_verdict_decides_which_side_of_the_story_a_run_is(tmp_path: Path):
    runs = {"R-1": _run("T-1")}
    pipeline = _pipeline(tmp_path, None, runs)
    trajectory = pipeline.trajectory("R-1", verdict="solved")
    assert trajectory.origin == "success"
    trajectory = pipeline.trajectory("R-1", verdict="unsolved")
    assert trajectory.origin == "failure"


def _candidate(task_id: str, cue: str, lesson_text: str, next_step: str) -> dict:
    return {
        "key": f"web-sqli/pitfall/{task_id}",
        "scene": "web-sqli",
        "type": "pitfall",
        "cue": cue,
        "lesson": lesson_text,
        "next_step": next_step,
        "origin": "failure",
        "confidence": 0.6,
        "evidence": [],
        "runs": [f"R-{task_id}"],
        "tasks": [task_id],
        "lesson_id": f"L-{task_id}",
        "created_at": "2026-12-11T00:00:00+08:00",
        "updated_at": "2026-12-11T00:00:00+08:00",
        "promoted": False,
    }


def _two_wordings() -> list[dict]:
    return [
        _candidate("T-1",
                   "响应是 HTTP 500，页面里回显了 SQL 语法错误",
                   "目标把数据库错误直接回显出来，可以改用报错注入",
                   "用 web.request 发一个带引号的参数，看错误里的 SQL 片段"),
        _candidate("T-2",
                   "报错文本出现 You have an error in your SQL syntax，状态码 500",
                   "数据库的报错原文被目标直接吐出来，报错注入这条路是通的",
                   "用 web.request POST 一个引号未闭合的参数，读回显里的表名列"),
    ]


def test_the_model_groups_the_lessons_that_say_the_same_thing(tmp_path: Path):
    """Two wordings of one lesson are merged into one candidate with two tasks."""
    answer = json.dumps({
        "clusters": [{
            "members": [0, 1],
            "cue": "响应是 HTTP 500，页面里回显了 SQL 语法错误",
            "lesson": "目标把数据库错误直接回显出来，可以改用报错注入",
            "next_step": "用 web.request 发一个带引号的参数，看错误里的 SQL 片段",
            "confidence": 0.8,
        }]
    }, ensure_ascii=False)
    gateway = FakeGateway({"consolidate": answer})
    pipeline = _pipeline(tmp_path, gateway)
    pipeline.save_candidates(_two_wordings())
    merged = pipeline.consolidate(gateway=gateway)
    assert len(merged) == 1
    record = merged[0]
    assert record["consolidated"] is True
    assert set(record["tasks"]) == {"T-1", "T-2"}
    assert len(record["members"]) == 2


def test_consolidation_is_idempotent(tmp_path: Path):
    answer = json.dumps({
        "clusters": [{
            "members": [0, 1],
            "cue": "响应是 HTTP 500，页面里回显了 SQL 语法错误",
            "lesson": "目标把数据库错误直接回显出来，可以改用报错注入",
            "next_step": "用 web.request 发一个带引号的参数，看错误里的 SQL 片段",
            "confidence": 0.8,
        }]
    }, ensure_ascii=False)
    gateway = FakeGateway({"consolidate": answer})
    pipeline = _pipeline(tmp_path, gateway)
    pipeline.save_candidates(_two_wordings())
    first = pipeline.consolidate(gateway=gateway)
    assert len(first) == 1
    snapshot = pipeline.candidate_path.read_text(encoding="utf-8")
    assert pipeline.consolidate(gateway=gateway) == []
    assert pipeline.candidate_path.read_text(encoding="utf-8") == snapshot


def test_a_consolidated_lesson_is_promoted_and_the_members_are_not(tmp_path: Path):
    answer = json.dumps({
        "clusters": [{
            "members": [0, 1],
            "cue": "响应是 HTTP 500，页面里回显了 SQL 语法错误",
            "lesson": "目标把数据库错误直接回显出来，可以改用报错注入",
            "next_step": "用 web.request 发一个带引号的参数，看错误里的 SQL 片段",
            "confidence": 0.8,
        }]
    }, ensure_ascii=False)
    gateway = FakeGateway({"consolidate": answer})
    pipeline = _pipeline(tmp_path, gateway)
    pipeline.save_candidates(_two_wordings())
    pipeline.consolidate(gateway=gateway)
    promoted = pipeline.promote(min_support=2)
    assert len(promoted) == 1
    body = pipeline.lesson_file("web-sqli").read_text(encoding="utf-8")
    assert body.count("HTTP 500") == 1


def test_a_cluster_that_is_not_about_its_members_is_rejected(tmp_path: Path):
    answer = json.dumps({
        "clusters": [{
            "members": [0, 1],
            "cue": "响应头里出现 X-Powered-By: PHP/7.1.33",
            "lesson": "目标是 PHP 应用，可以找 PHP 相关的已知漏洞",
            "next_step": "用 web.request 读响应头，然后用 knowledge.lookup 查 PHP 漏洞",
            "confidence": 0.8,
        }]
    }, ensure_ascii=False)
    gateway = FakeGateway({"consolidate": answer})
    pipeline = _pipeline(tmp_path, gateway)
    pipeline.save_candidates(_two_wordings())
    assert pipeline.consolidate(gateway=gateway) == []


def test_a_record_that_fails_the_gates_is_never_promoted(tmp_path: Path):
    """The pool is a file on disk: the gates are checked again on the way out."""
    pipeline = _pipeline(tmp_path, None)
    record = _candidate("T-1", "页面里出现 FLAG{1234567890abcdef}", "答案就在这里", "用 web.request 提交")
    record["tasks"] = ["T-1", "T-2"]
    pipeline.save_candidates([record])
    assert pipeline.promote(min_support=2) == []
    assert not pipeline.lesson_file("web-sqli").exists()


def test_an_existing_empty_pool_clears_derived_lessons(tmp_path: Path):
    pipeline = _pipeline(tmp_path, None)
    path = pipeline.lesson_file("web-sqli")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# generated lesson file\n", encoding="utf-8")
    pipeline.save_candidates([])
    assert pipeline.promote(min_support=2) == []
    assert not path.exists()
