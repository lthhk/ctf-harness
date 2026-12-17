"""W5 retrieval quality: structured chunks, locatable sections, no example answers.

Covers the plan's regression cases T14 and T15:
  * a fixed query set returns usable sections, never a fence or a stray bracket;
  * the catalog and the lookup results never carry a concrete example answer.
"""
from __future__ import annotations

import re

import pytest

from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.reference_guard import is_example_answer, redact_examples
from ctf_harness.retrieval.chunking import chunk_markdown, is_punctuation_only
from ctf_harness.retrieval.router import RetrievalRouter
pytestmark = pytest.mark.skipif(
    (not (PROJECT_ROOT / "knowledge").is_dir() or not (PROJECT_ROOT / "docs" / "knowledge").is_dir()),
    reason="private knowledge corpus is not shipped",
)

FIXED_QUERIES = [
    "通用位标记 假加密",
    "php://filter 读取源码",
    "栈溢出 偏移 计算",
    "SSTI jinja2 检测",
    "ret2libc libc 基址",
    "tshark 导出 http 对象",
]


@pytest.mark.p1
def test_a_fixed_query_set_returns_usable_sections():
    router = RetrievalRouter(Settings.load())
    router.index_all()
    for query in FIXED_QUERIES:
        results = router.retrieve(query, top_k=3)
        assert results, f"no result for {query!r}"
        for row in results:
            snippet = row["snippet"]
            assert snippet.strip(), "an empty snippet is not a section"
            assert not is_punctuation_only(snippet), (
                f"{query!r} returned a punctuation-only chunk: {snippet[:40]!r}")
            assert row["source"]["chunk_id"]
            assert row["source"]["document_id"]
            assert row["source"]["heading_path"], "a section must know where it comes from"


@pytest.mark.p1
def test_a_retrieved_section_is_present_in_the_source_document():
    router = RetrievalRouter(Settings.load())
    router.index_all()
    row = router.retrieve("php://filter 读取源码", top_k=1)[0]
    corpus_root = {
        "knowledge_corpus": PROJECT_ROOT / "docs" / "knowledge",
        "seed_corpus": PROJECT_ROOT / "knowledge",
        "skill_corpus": PROJECT_ROOT / "skill_registry",
    }[row["corpus"]]
    source = corpus_root / row["source"]["file"]
    assert row["snippet"].strip() in source.read_text(encoding="utf-8")


@pytest.mark.p1
def test_the_catalog_never_carries_an_example_answer():
    from ctf_harness.adapters.local_dir import LocalChallengeAdapter
    from ctf_harness.knowledge.manager import KnowledgeManager

    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    manager = KnowledgeManager(Settings.load(), retrieval_router=RetrievalRouter(Settings.load()))
    catalog = manager.catalog_for_task(loaded, ["web-lfi"], query="文件包含 php filter")
    assert catalog
    for entry in catalog:
        blob = f"{entry['title']} {entry['hint']}"
        assert not re.search(r"(?i)flag\{[^}]{1,80}\}", blob), \
            f"the catalog must not expose example answers: {blob[:120]}"


@pytest.mark.p1
def test_reference_material_is_redacted_before_it_reaches_the_model():
    from ctf_harness.skills.loader import SkillLoader

    text = "示例：flag{th14_1s_m3_fl4g} 是资料里的样例答案"
    redacted = redact_examples(text)
    assert "th14_1s_m3_fl4g" not in redacted
    assert "EXAMPLE_REDACTED" in redacted

    loader = SkillLoader(PROJECT_ROOT / "skill_registry")
    for skill_id in ("web-lfi", "web-sqli", "web-ssti", "ctf-router", "crypto-analysis"):
        body = loader.read(skill_id)["body"]
        assert not re.search(r"(?i)flag\{[^}]{1,80}\}", body), \
            f"{skill_id} still exposes an example answer to the model"


@pytest.mark.p1
def test_a_reference_example_is_recognised_control_side():
    assert is_example_answer("flag{th14_1s_m3_fl4g}", PROJECT_ROOT)
    assert is_example_answer("FLAG{th14_1s_m3_fl4g}", PROJECT_ROOT)
    assert not is_example_answer("flag{real_answer_from_the_target}", PROJECT_ROOT)


@pytest.mark.p1
def test_chunking_keeps_sections_and_whole_code_blocks():
    document = (
        "# 标题\n\n第一段内容说明。\n\n```bash\nls -la\n```\n\n"
        "## 子标题\n\n第二段内容。\n\n```\n```\n"
    )
    chunks = chunk_markdown(document, path="doc.md", corpus="seed_corpus")
    assert chunks
    headings = {tuple(chunk.heading_path) for chunk in chunks}
    assert ("标题",) in headings
    assert ("标题", "子标题") in headings
    for chunk in chunks:
        assert not is_punctuation_only(chunk.text)
        assert chunk.chunk_id.startswith(chunk.document_id)
    code_chunks = [chunk for chunk in chunks if "```bash" in chunk.text]
    assert code_chunks, "a fenced block must stay in one chunk"
    assert all(chunk.text.count("```") % 2 == 0 for chunk in code_chunks)


@pytest.mark.p1
def test_a_result_can_be_read_further_in_its_document():
    """The lookup returns a document id; the same call can continue in that document."""
    from ctf_harness.knowledge.manager import KnowledgeManager

    router = RetrievalRouter(Settings.load())
    router.index_all()
    result = router.retrieve("php://filter 读取源码", top_k=1)[0]
    document_id = result["source"].get("document_id")
    assert document_id

    manager = KnowledgeManager(Settings.load(), retrieval_router=router)
    sections = manager.read_document(document_id, result["source"].get("chunk_id"))
    assert sections, "the document must be readable further"
    assert all(section.document_id == document_id for section in sections)
    assert all(section.chunk_id for section in sections)
    assert not any("flag{" in section.text.lower() for section in sections), \
        "example answers stay redacted when the document is read further"
