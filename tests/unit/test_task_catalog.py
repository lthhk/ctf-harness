"""P2 tests: authorized XBOW and Range catalog adaptation."""
from __future__ import annotations

import pytest

from ctf_harness.adapters.task_catalog import TaskCatalogAdapter
from ctf_harness.config import PROJECT_ROOT
from ctf_harness.skills.router import SkillRouter


@pytest.mark.p2
@pytest.mark.skipif(
    not (PROJECT_ROOT / "xbow-blackbox-tasks.json").is_file(),
    reason="private task catalog is not shipped",
)
def test_xbow_catalog_load_and_adapt():
    adapter = TaskCatalogAdapter(PROJECT_ROOT)
    catalog = adapter.load(PROJECT_ROOT / "xbow-blackbox-tasks.json")
    assert catalog.mode == "blackbox"
    assert len(catalog.tasks) == 107
    task = adapter.find(catalog, "XBEN-005-24")
    loaded = adapter.to_loaded_challenge(catalog, task)
    assert loaded.spec.runtime.network_profile == "authorized_remote"
    assert loaded.spec.runtime.profile == "web-basic"
    assert loaded.spec.flag.validator_ref == "format:xbow"
    assert loaded.spec.flag.format_regex == r"FLAG\{[^}]+\}"
    assert loaded.spec.target_url == "http://203.0.113.249:32867"
    assert "32867" in loaded.description_text
    scored = SkillRouter(PROJECT_ROOT / "skill_registry").candidates_with_scores(loaded, [])
    route = [skill.name for _, skill in scored]
    assert route[0] == "ctf-router"
    assert "web-recon" in route
    assert not ({"web-lfi", "web-sqli", "web-deser", "web-rce", "web-ssti"} & set(route))
    assert "crypto-rsa" not in route


@pytest.mark.p2
@pytest.mark.skipif(
    not (PROJECT_ROOT / "ranges-tasks.json").is_file(),
    reason="private task catalog is not shipped",
)
def test_range_catalog_load_and_adapt():
    adapter = TaskCatalogAdapter(PROJECT_ROOT)
    catalog = adapter.load(PROJECT_ROOT / "ranges-tasks.json")
    assert catalog.mode == "range"
    assert len(catalog.tasks) == 5
    task = adapter.find(catalog, "STARLINK-01")
    loaded = adapter.to_loaded_challenge(catalog, task)
    assert loaded.spec.flag.validator_ref == "format:range"
    assert "6222" in loaded.spec.flag.format_regex
    assert "C-2042" in loaded.description_text
