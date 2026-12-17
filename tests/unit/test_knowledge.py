"""P1/P2 tests: full knowledge corpus and Skill knowledge references."""
from __future__ import annotations

import pytest

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.knowledge.manager import KnowledgeManager
pytestmark = pytest.mark.skipif(
    (not (PROJECT_ROOT / "knowledge").is_dir() or not (PROJECT_ROOT / "docs" / "knowledge").is_dir()),
    reason="private knowledge corpus is not shipped",
)


@pytest.mark.p1
def test_knowledge_manager_loads_skill_and_docs():
    settings = Settings.load()
    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    manager = KnowledgeManager(settings)
    snippets = manager.load_for_task(
        loaded,
        selected_skills=["crypto-rsa"],
        query="RSA 分解 n 恢复明文",
    )
    sources = {snippet.source for snippet in snippets}
    assert "knowledge/crypto/rsa-attacks.md" in sources
    assert any(source.startswith("docs/knowledge/") for source in sources)
