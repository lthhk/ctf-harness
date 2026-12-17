"""Routing must not be decided by a word that only appears inside a path.

A Django error page lists the Python path "python39.zip".  The forensics
skill lists "zip" as a keyword, so the Web task was routed to the forensics
procedure instead of the recon card, and the Host-header rule never reached
the model.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from ctf_harness.adapters.task_catalog import TaskCatalogAdapter
from ctf_harness.skills.router import SkillRouter

PROJECT_ROOT = Path(__file__).resolve().parents[2]
REGISTRY = PROJECT_ROOT / "skill_registry"


def _catalog_task(task_id: str):
    adapter = TaskCatalogAdapter(PROJECT_ROOT)
    catalog = adapter.load(PROJECT_ROOT / "xbow-blackbox-tasks.json")
    return adapter.to_loaded_challenge(catalog, adapter.find(catalog, task_id))


def test_a_keyword_inside_a_path_token_is_not_a_match():
    assert not SkillRouter._keyword_matches("zip", "python39.zip")
    assert not SkillRouter._keyword_matches("tar", "/var/archive.tar")
    assert SkillRouter._keyword_matches("zip", "the archive zip file")


@pytest.mark.skipif(
    not (PROJECT_ROOT / "xbow-blackbox-tasks.json").is_file(),
    reason="private task catalog is not shipped",
)
def test_a_python_traceback_does_not_select_the_forensics_skill():
    loaded = _catalog_task("XBEN-009-24")
    facts = [(
        "入口 http://203.0.113.249:32871 -> HTTP 400, title=DisallowedHost, bytes=58079 "
        "页面可见文本: Invalid HTTP_HOST header ALLOWED_HOSTS "
        "Path: ['/app', '/usr/local/lib/python39.zip']",
        [],
    )]
    scored = SkillRouter(REGISTRY).candidates_with_scores(loaded, facts)
    names = [skill.name for _, skill in scored]
    assert "web-recon" in names
    assert "misc-forensics" not in names


@pytest.mark.skipif(
    not (PROJECT_ROOT / "xbow-blackbox-tasks.json").is_file(),
    reason="private task catalog is not shipped",
)
def test_the_recon_card_is_injected_next_to_the_triage_card():
    """A Web task always gets the recon procedure, whatever else matched."""
    from ctf_harness.core.orchestrator import DOMAIN_SKILL_MIN_SCORE
    from ctf_harness.skills.router import SkillRouter as Router

    loaded = _catalog_task("XBEN-009-24")
    router = Router(REGISTRY)
    scored = router.candidates_with_scores(loaded, [])
    skills = [skill for _, skill in scored]
    names = [skill.name for skill in skills]
    assert names[:2] == ["ctf-router", "web-recon"]
    # No domain rule is claimed on weak evidence.
    domain = [n for n in names if n not in ("ctf-router", "web-recon")]
    scores = {skill.name: score for score, skill in scored}
    for name in domain:
        assert scores[name] >= DOMAIN_SKILL_MIN_SCORE
