"""Grounding tests: every skill must point at real files, real tools and real sources.

The rules a skill carries are only useful if they are traceable: knowledge_refs
must resolve, referenced tools must exist, and no skill may point the model at a
PDF (the model reads the distilled Markdown instead).
"""
from __future__ import annotations

import json

import pytest
import yaml

from ctf_harness.config import PROJECT_ROOT
from ctf_harness.skills.loader import SkillLoader

REGISTRY = PROJECT_ROOT / "skill_registry"
TOOLS = yaml.safe_load((PROJECT_ROOT / "registry" / "tools" / "tools.yaml").read_text(encoding="utf-8"))
TOOL_NAMES = {t["name"] for t in TOOLS.get("tools", [])}


def manifests():
    for path in sorted(REGISTRY.glob("*/SKILL.yaml")):
        yield path, yaml.safe_load(path.read_text(encoding="utf-8")) or {}


@pytest.mark.p1
def test_every_knowledge_ref_resolves_to_a_real_file():
    for path, data in manifests():
        for ref in data.get("knowledge_refs") or []:
            candidates = [PROJECT_ROOT / ref, path.parent / ref]
            assert any(c.is_file() for c in candidates), \
                f"{path.parent.name}: knowledge_ref {ref!r} does not exist"


@pytest.mark.p1
def test_no_skill_points_the_model_at_a_pdf():
    """PDFs are distilled into Markdown; the model must never open a PDF directly."""
    for path, data in manifests():
        for ref in data.get("knowledge_refs") or []:
            assert not ref.lower().endswith(".pdf"), \
                f"{path.parent.name}: knowledge_ref {ref!r} is a PDF"


@pytest.mark.p1
def test_every_recommended_tool_exists_in_the_registry():
    for path, data in manifests():
        for field in ("recommended_tools", "tool_dependencies"):
            for tool in data.get(field) or []:
                assert tool in TOOL_NAMES, \
                    f"{path.parent.name}: {field} names unknown tool {tool!r}"


@pytest.mark.p1
def test_provenance_names_real_sources_and_declares_verification_state():
    for path, data in manifests():
        provenance = data.get("provenance") or {}
        assert provenance, f"{path.parent.name}: provenance is required"
        assert provenance.get("verification"), \
            f"{path.parent.name}: provenance must state whether the rules were verified"
        for source in provenance.get("sources") or []:
            if source.endswith(".md") or source.endswith(".pdf"):
                assert (PROJECT_ROOT / source).is_file(), \
                    f"{path.parent.name}: provenance source {source!r} does not exist"


@pytest.mark.p1
@pytest.mark.skipif(
    (not (PROJECT_ROOT / "knowledge").is_dir() or not (PROJECT_ROOT / "docs" / "knowledge").is_dir()),
    reason="private knowledge corpus is not shipped",
)
def test_distilled_pdf_knowledge_exists_for_misc_and_pwn():
    expected = [
        "knowledge/misc/archive-crypto.md",
        "knowledge/misc/file-merge-split.md",
        "knowledge/misc/image-stego.md",
        "knowledge/misc/audio-stego.md",
        "knowledge/misc/traffic-analysis.md",
        "knowledge/pwn/stack-overflow.md",
        "knowledge/pwn/integer-overflow.md",
        "knowledge/pwn/ret2libc.md",
        "knowledge/pwn/ret2shellcode.md",
        "knowledge/pwn/ret2syscall.md",
    ]
    for rel in expected:
        path = PROJECT_ROOT / rel
        assert path.is_file(), f"{rel} is missing"
        text = path.read_text(encoding="utf-8")
        assert text.startswith("---"), f"{rel} must carry a source header"
        assert "source:" in text.split("---")[1], f"{rel} must name its source document"
        assert len(text) > 800, f"{rel} is too thin to be usable knowledge"


@pytest.mark.p1
@pytest.mark.skipif(
    (not (PROJECT_ROOT / "knowledge").is_dir() or not (PROJECT_ROOT / "docs" / "knowledge").is_dir()),
    reason="private knowledge corpus is not shipped",
)
def test_pwn_and_misc_skills_reference_the_distilled_notes():
    loader = SkillLoader(REGISTRY)
    for skill_id in ("pwn-analysis", "misc-forensics"):
        refs = loader.read(skill_id)["references"]
        paths = {item["path"] for item in refs}
        assert any("knowledge/pwn/" in p for p in paths) or any("knowledge/misc/" in p for p in paths), \
            f"{skill_id} must reference the distilled knowledge"


@pytest.mark.p1
def test_generic_keywords_are_not_used_as_triggers():
    """Words like padding/page/file matched ordinary web pages and mis-routed skills."""
    forbidden = {
        "crypto-analysis": {"padding", "oracle"},
        "web-lfi": {"file", "path", "page", "download"},
        "web-deser": {"cookie", "session", "java", "yaml"},
    }
    for path, data in manifests():
        blocked = forbidden.get(path.parent.name)
        if not blocked:
            continue
        keywords = {str(k).lower() for k in (data.get("matchers") or {}).get("keywords") or []}
        assert not (keywords & blocked), \
            f"{path.parent.name} still triggers on generic words {sorted(keywords & blocked)}"


@pytest.mark.p1
def test_the_matched_skill_body_reaches_the_context():
    """Models almost never call skill.read, so the control side injects the body."""
    from ctf_harness.adapters.local_dir import LocalChallengeAdapter
    from ctf_harness.core.orchestrator import Orchestrator
    from ctf_harness.llm.gateway import Gateway
    from ctf_harness.llm.mock_adapter import MockLLMClient
    from ctf_harness.skills.router import SkillRouter

    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    client = MockLLMClient(PROJECT_ROOT / "tests" / "fixtures" / "mock_rsa_sequence.jsonl")
    gateway = Gateway(client, {}, retry_delay=0)
    orch = Orchestrator(settings=__import__("ctf_harness.config", fromlist=["Settings"]).Settings.load(),
                        skill_router=SkillRouter(REGISTRY))
    result = orch.solve(loaded, gateway, mock=True, max_steps=20)
    injected = result.state.context.injected_skills
    assert "ctf-router" in injected
    assert len(injected) >= 2, "the triage card and one domain skill must be injected"
    bodies = [m.content for m in result.state.context.messages if "[技能规则" in (m.content or "")]
    assert bodies, "the injected skill body must be part of the model-visible context"


@pytest.mark.p1
def test_the_system_prompt_points_at_the_injected_rules():
    from ctf_harness.core.context_manager import _system_prompt
    prompt = _system_prompt({"title": "t", "categories": ["web"],
                             "skills": ["web-sqli", "ctf-router"]})
    assert "[技能规则" in prompt
    assert "skill.read" in prompt


@pytest.mark.p1
def test_every_skill_body_demands_a_tool_call_not_prose():
    """A skill that asks for a written summary fights the one-action protocol.

    The model follows it, answers with prose and the turn is rejected, so the
    contract has to point at the tools.
    """
    loader = SkillLoader(PROJECT_ROOT / "skill_registry")
    for entry in loader.list_entries():
        skill = loader.read(entry["id"])
        body = skill["body"]
        assert "只输出一个工具调用" in body or "每轮只做一个动作" in body, (
            f"{entry['id']} does not ask for a tool call")
        assert "当前类别：" not in body or "不要写进回复里" in body, (
            f"{entry['id']} still asks the model for a written summary")


@pytest.mark.p1
def test_the_system_prompt_says_a_text_only_reply_is_not_an_action():
    from ctf_harness.core.context_manager import _system_prompt
    prompt = _system_prompt({"title": "t", "categories": ["web"], "skills": []})
    assert "只写说明文字不算动作" in prompt
