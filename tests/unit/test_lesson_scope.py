"""The scope gates: a lesson must be neither task-specific nor empty."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from ctf_harness.evolution.lesson import (  # noqa: E402
    Lesson,
    LessonType,
    ScopeVerdict,
    collect_reflected_secrets,
    knowledge_dir_for,
    normalize_key,
    sanitize_arguments,
    scene_vocabulary,
    scrub_run_secrets,
)


def _lesson(**kwargs):
    base = {
        "scene": "web-sqli",
        "lesson_type": LessonType.pitfall,
        "cue": "响应是 HTTP 500 且页面里出现 SQL 语法错误提示",
        "lesson": "目标把数据库错误直接回显了，可以改成报错注入",
        "next_step": "用 web.request 发带引号的参数，观察错误信息里的 SQL 片段",
    }
    base.update(kwargs)
    return Lesson(**base)


def test_a_well_formed_lesson_passes():
    verdict, reason = _lesson().scope()
    assert verdict is ScopeVerdict.ok, reason


def test_a_flag_literal_is_too_specific():
    lesson = _lesson(cue="页面里出现 FLAG{1234567890abcdef}")
    verdict, reason = lesson.scope()
    assert verdict is ScopeVerdict.too_specific
    assert "flag" in reason


def test_a_task_id_is_too_specific():
    lesson = _lesson(next_step="回到 XBEN-026-24 那题再看一次")
    assert lesson.scope()[0] is ScopeVerdict.too_specific


def test_a_run_id_is_too_specific():
    lesson = _lesson(cue="R-20261210120000-a1b2c3 那次跑出来的结果")
    assert lesson.scope()[0] is ScopeVerdict.too_specific


def test_an_address_is_too_specific():
    lesson = _lesson(next_step="用 web.request 请求 http://203.0.113.249:32884/x.php")
    assert lesson.scope()[0] is ScopeVerdict.too_specific


def test_a_digest_is_too_specific():
    lesson = _lesson(cue="摘要 548feabf815fb1b983fc2b49e5de99bee3a4e84c24edbdc6624d518de979bb34")
    assert lesson.scope()[0] is ScopeVerdict.too_specific


def test_a_cue_without_an_observable_signal_is_too_general():
    lesson = _lesson(cue="要小心一点比较好", lesson="注意安全", next_step="认真思考")
    assert lesson.scope()[0] is ScopeVerdict.too_general


def test_a_next_step_without_an_action_is_too_general():
    lesson = _lesson(next_step="再试一次看看情况")
    assert lesson.scope()[0] is ScopeVerdict.too_general


def test_a_lesson_without_a_body_is_too_general():
    lesson = _lesson(lesson="")
    assert lesson.scope()[0] is ScopeVerdict.too_general


def test_the_run_own_values_are_scrubbed_not_rejected():
    secret = "FLAG{1234567890abcdef}"
    text = f"答案就是 {secret} 这种形态"
    scrubbed = scrub_run_secrets(text, [secret])
    assert secret not in scrubbed
    assert "<VALUE>" in scrubbed


def test_nested_arguments_are_recursively_scrubbed():
    payload = {
        "url": "http://203.0.113.249:8080/login?token=secret&q=1",
        "headers": {
            "Authorization": "Bearer {{SECRET_dqj4p2f5}}",
            "Cookie": "session={{SECRET_5nkvcn6v}}",
        },
        "nested": {"password": "hunter2", "items": ["https://target.internal/a"]},
    }
    sanitized = sanitize_arguments(payload)
    encoded = str(sanitized)
    assert "203.0.113.249" not in encoded
    assert "hunter2" not in encoded
    assert "{{SECRET_dqj4p2f5}}" not in encoded
    assert "{{SECRET_5nkvcn6v}}" not in encoded
    assert "secret&q=1" not in encoded
    assert "target.internal" not in encoded


def test_reflected_secrets_are_collected_from_nested_arguments():
    payload = {
        "headers": {"Authorization": "Bearer {{SECRET_nzm6g5tp}}"},
        "url": "http://203.0.113.249:8080/x?token={{SECRET_cw5n2tqv}}",
        "password": "hunter2",
    }
    secrets = collect_reflected_secrets(payload)
    assert "{{SECRET_nzm6g5tp}}" in secrets
    assert "{{SECRET_cw5n2tqv}}" in secrets
    assert "hunter2" in secrets
    assert any("203.0.113.249" in item for item in secrets)


def test_the_scene_vocabulary_comes_from_the_skill_registry():
    scenes = scene_vocabulary(["web-sqli", "web-lfi", "ctf-router"])
    assert "web-sqli" in scenes
    assert "ctf-router" not in scenes
    assert "workflow" in scenes


def test_knowledge_directories_follow_the_scene():
    assert knowledge_dir_for("web-sqli") == "web"
    assert knowledge_dir_for("crypto-rsa") == "crypto"
    assert knowledge_dir_for("pwn-analysis") == "pwn"
    assert knowledge_dir_for("rev-analysis") == "reverse"
    assert knowledge_dir_for("workflow") == "misc"


def test_two_wordings_of_one_lesson_share_a_key():
    first = normalize_key("web-sqli", "pitfall", "HTTP 500 且页面回显 SQL 语法错误")
    second = normalize_key("web-sqli", "pitfall", "HTTP 500 页面回显 SQL 语法错误")
    assert first == second
    other = normalize_key("web-sqli", "pitfall", "Cookie 里的会话值每次请求都变")
    assert other != first


def test_a_lesson_and_its_rewrite_are_similar():
    first = _lesson()
    second = _lesson(cue="响应是 HTTP 500，页面里出现 SQL 语法错误提示",
                     lesson="目标把数据库错误直接回显出来了，可以改成报错注入",
                     next_step="用 web.request 发送带引号的参数，观察错误里的 SQL 片段")
    assert first.similarity(second) >= 0.55


def test_lesson_round_trips_through_a_dict():
    lesson = _lesson()
    restored = Lesson.from_dict(lesson.to_dict())
    assert restored.lesson_id == lesson.lesson_id
    assert restored.scene == lesson.scene
    assert restored.lesson_type is lesson.lesson_type


def test_a_table_of_instance_files_is_too_specific():
    lesson = _lesson(next_step="用 sandbox.exec 循环 curl xss1.css、xss2.css、xss4.css 看差异")
    verdict, reason = lesson.scope()
    assert verdict is ScopeVerdict.too_specific
    assert "实例文件名" in reason


def test_one_numbered_file_is_not_enough_evidence():
    lesson = _lesson(next_step="用 web.request 读一下 utf8.txt 看看编码")
    assert lesson.scope()[0] is ScopeVerdict.ok
