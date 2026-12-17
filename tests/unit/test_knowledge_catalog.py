"""The knowledge directory has to name every document of the family.

The catalogue is browsable: the symptom decides the topic and the text is
fetched on demand. Ranking a family down to a few documents hides the one the
model needs, which is worse than listing a few too many.
"""
from __future__ import annotations

import pytest

from ctf_harness.adapters.task_catalog import TaskCatalogAdapter
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.knowledge.manager import KnowledgeManager
pytestmark = pytest.mark.skipif(
    (not (PROJECT_ROOT / "knowledge").is_dir() or not (PROJECT_ROOT / "docs" / "knowledge").is_dir() or not (PROJECT_ROOT / "xbow-blackbox-tasks.json").is_file() or not (PROJECT_ROOT / "challs" / "proto-rsa-tiny").is_dir()),
    reason="private knowledge corpus / task catalogs are not shipped",
)


def _loaded(catalog_name: str, task_id: str):
    adapter = TaskCatalogAdapter(PROJECT_ROOT)
    catalog = adapter.load(PROJECT_ROOT / catalog_name)
    return adapter.to_loaded_challenge(catalog, adapter.find(catalog, task_id))


@pytest.mark.p1
def test_a_web_task_lists_every_web_document():
    loaded = _loaded("xbow-blackbox-tasks.json", "XBEN-006-24")
    catalog = KnowledgeManager(Settings.load()).catalog_for_task(
        loaded, ["ctf-router", "web-recon"], query="XBOW XBEN-006-24 web blackbox")
    sources = {entry["source"] for entry in catalog}
    assert "docs/knowledge/2.Web-SQL注入漏洞.md" in sources
    assert "docs/knowledge/1.Web-文件包含漏洞.md" in sources
    assert "docs/knowledge/5.Web-模板注入漏洞.md" in sources
    # A web task does not get the crypto family.
    assert not any("Crypto" in source for source in sources)


@pytest.mark.p1
def test_a_crypto_task_lists_the_crypto_documents():
    from ctf_harness.adapters.local_dir import LocalChallengeAdapter

    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "proto-rsa-tiny")
    catalog = KnowledgeManager(Settings.load()).catalog_for_task(
        loaded, ["crypto-rsa"], query="RSA 分解 n 恢复明文")
    sources = {entry["source"] for entry in catalog}
    assert any("crypto" in source.lower() for source in sources)
    assert not any("Web-" in source for source in sources)
