"""P1/P3 unit tests: skill manifest, version states, lint, experience filter."""
import pytest

from ctf_harness.models.skill import SkillManifest, SkillStatus
from ctf_harness.skills.lint import lint_skill
from ctf_harness.skills.router import SkillRouter
from ctf_harness.evolution.experience_filter import ExperienceFilter
from ctf_harness.config import PROJECT_ROOT


@pytest.mark.p1
def test_skill_manifest_schema():
    s = SkillManifest(name="x", version="1.0.0", status=SkillStatus.active,
                      recommended_tools=["sandbox.exec"])
    assert s.status == SkillStatus.active
    assert s.model_dump()["version"] == "1.0.0"


@pytest.mark.p1
def test_lint_active_skill():
    report = lint_skill(PROJECT_ROOT / "skill_registry" / "crypto-rsa")
    assert report["ok"] is True, report


@pytest.mark.p3
def test_experience_filter_scrub():
    text = "flag{secret123} and ctfd_abc123 token"
    scrubbed = ExperienceFilter.scrub(text)
    assert "secret123" not in scrubbed
    assert "ctfd_abc123" not in scrubbed
    assert "<FLAG_REDACTED>" in scrubbed


@pytest.mark.p1
def test_router_keeps_two_character_chinese_keywords():
    assert SkillRouter._keyword_matches("注入", "页面存在注入")
    assert not SkillRouter._keyword_matches("注入", "页面存在漏洞")
    assert not SkillRouter._keyword_matches("n", "web page")
    assert SkillRouter._keyword_matches("sql", "sql injection")
    assert not SkillRouter._keyword_matches("sql", "mysql")


@pytest.mark.p1
def test_system_prompt_asks_for_skill_discovery():
    from ctf_harness.core.context_manager import _system_prompt
    prompt = _system_prompt({"title": "t", "categories": ["web"],
                             "skills": ["web-sqli", "ctf-router"]})
    assert "skill.list" in prompt and "skill.read" in prompt
    assert "web-sqli" in prompt and "ctf-router" in prompt


@pytest.mark.p1
def test_router_is_always_offered_first():
    from ctf_harness.adapters.local_dir import LoadedChallenge, LocalChallengeAdapter
    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    spec = loaded.spec.model_copy(update={"title": "mystery", "attachments": [],
                                          "category_hints": []})
    unknown = LoadedChallenge(spec=spec, root=loaded.root, description_text="mystery")
    scored = SkillRouter(PROJECT_ROOT / "skill_registry").candidates_with_scores(unknown, [])
    assert [s.name for _, s in scored][:1] == ["ctf-router"]
