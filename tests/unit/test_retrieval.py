"""P1/P2 unit tests: retrieval router dispatch, FTS source, code graph revision."""
import pytest

from ctf_harness.retrieval.router import QueryPlanner, RetrievalRouter
from ctf_harness.retrieval.metrics import recall_at_k, mrr, ndcg_at_k, compute_metrics
from ctf_harness.config import PROJECT_ROOT, Settings


@pytest.mark.p1
def test_query_dispatch():
    assert QueryPlanner.classify("handle_request 调用了谁 调用链") == "code_graph"
    assert QueryPlanner.classify("全局总结这类题目的规律") == "graphrag"
    assert QueryPlanner.classify("这个概念的原理是什么 类似的") == "vector"
    assert QueryPlanner.classify("public.pem modulus 参数") == "fts"


@pytest.mark.p1
@pytest.mark.skipif(
    (not (PROJECT_ROOT / "knowledge").is_dir() or not (PROJECT_ROOT / "docs" / "knowledge").is_dir()),
    reason="private knowledge corpus is not shipped",
)
def test_fts_source_verifiable(settings):
    r = RetrievalRouter(settings)
    r.index_all()
    res = r.fts.search("Wiener", top_k=3)
    assert res
    row = res[0]
    assert row["retrieval_method"] == "fts"
    assert row["source"]["file"].endswith(".md")
    assert row["source"]["line_start"] > 0
    assert row["score_type"] == "bm25_score"
    # verify line is present in the original file
    corpus_root = {
        "knowledge_corpus": PROJECT_ROOT / "docs" / "knowledge",
        "seed_corpus": PROJECT_ROOT / "knowledge",
    }[row["corpus"]]
    src = corpus_root / row["source"]["file"]
    text = src.read_text(encoding="utf-8")
    # A chunk result must be verifiable against the original document.
    assert row["source"]["chunk_id"]
    assert row["source"]["document_id"]
    assert row["snippet"].strip() in text
    assert row["source"]["heading_path"]


@pytest.mark.p3
def test_retrieval_metrics():
    retrieved = ["a", "b", "c", "d"]
    relevant = {"c"}
    assert recall_at_k(retrieved, relevant, 3) == 1.0
    assert mrr(retrieved, relevant) == 1 / 3
    assert ndcg_at_k(retrieved, relevant, 4) > 0
    out = compute_metrics(retrieved, relevant, [1, 3, 5])
    assert "recall@3" in out and "mrr" in out
