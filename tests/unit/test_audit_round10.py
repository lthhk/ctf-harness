"""Regression tests for the tenth audit round (retrieval, quota, allow-target)."""
from __future__ import annotations

from pathlib import Path

from ctf_harness.config import Settings
from ctf_harness.retrieval.router import RetrievalRouter


def test_a_result_carries_a_real_line_range():
    """`line_end` used to be a second copy of `line_start`."""
    router = RetrievalRouter(Settings.load())
    results = router.retrieve("natas session PHPSESSID", top_k=3)
    assert results, "the corpus must answer this query"
    for item in results:
        source = item["source"]
        if "line_start" in source and "line_end" in source:
            assert source["line_end"] >= source["line_start"]
            assert source["line_end"] > source["line_start"], source


def test_an_unchanged_corpus_is_not_reindexed():
    """Every new router used to clear and rewrite the shared FTS file."""
    settings = Settings.load()
    first = RetrievalRouter(settings)
    first.index_all()
    second = RetrievalRouter(settings)
    before = second.fts.row_count()
    stats = second.index_all()
    assert stats["fts"] > 0
    assert second.fts.row_count() == before


def test_a_changed_corpus_is_reindexed(tmp_path):
    settings = Settings.load()
    router = RetrievalRouter(settings)
    router.index_all()
    stored = router.fts.stored_fingerprint()
    assert stored
    # the fingerprint is what a changed source file would change
    other = RetrievalRouter(settings)
    other.fts.set_fingerprint("sha256:" + "0" * 64)
    stats = other.index_all()
    assert other.fts.stored_fingerprint() == stored
    assert stats["fts"] > 0


def test_the_console_search_uses_the_retriever():
    """The API's KnowledgeManager must get a router, not the term-presence fallback."""
    import inspect

    from ctf_harness.api import app as api_app

    source = inspect.getsource(api_app)
    assert "retrieval_router=_console_router(settings)" in source
    assert source.count("KnowledgeManager(settings)") == 0


def test_ssh_allow_target_honours_the_port():
    import ctf_harness.tools.executor as module

    cls = next(getattr(module, n) for n in dir(module)
               if n.endswith("Executor") and "Policy" not in n)
    ex = cls.__new__(cls)
    ex.allow_targets = ["http://203.0.113.249:2220"]
    assert ex._host_allowed("203.0.113.249", 2220) is True
    assert ex._host_allowed("203.0.113.249", 22) is False
    ex.allow_targets = ["203.0.113.0/24"]
    assert ex._host_allowed("203.0.113.7", 22) is True
    assert ex._host_allowed("203.0.114.7", 22) is False


def test_a_symlinked_attachment_is_refused(tmp_path):
    from ctf_harness.adapters.local_dir import (ChallengeValidationError,
                                                 LocalChallengeAdapter)

    root = tmp_path / "chall"
    (root / "attachments").mkdir(parents=True)
    real = root / "attachments" / "real.txt"
    real.write_text("x", encoding="utf-8")
    (root / "attachments" / "link.txt").symlink_to(real)
    (root / "description.md").write_text("d", encoding="utf-8")
    (root / "challenge.yaml").write_text(
        "schema_version: 1\nchallenge_id: unit\ntitle: Unit\n"
        "description: description.md\nattachments: [attachments/link.txt]\n"
        "runtime: {kind: static, profile: base, network_profile: offline}\n"
        "flag: {format_regex: '^flag\\\\{[^}]+\\\\}$', validator_ref: 'local:unit'}\n",
        encoding="utf-8")
    validators = tmp_path / "validators"
    validators.mkdir()
    (validators / "registry.yaml").write_text("validators:\n  local:unit: unit.flag.json\n",
                                              encoding="utf-8")
    (validators / "unit.flag.json").write_text('{"salt": "s", "digest": "' + "0" * 64 + '"}',
                                               encoding="utf-8")
    with pytest.raises(ChallengeValidationError, match="symlink"):
        LocalChallengeAdapter(validators_root=validators).load(root)


import pytest  # noqa: E402  (used by the last test)
