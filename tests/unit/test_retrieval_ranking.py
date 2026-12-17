"""A term in the file name or the section heading says what a document is about.

Without the column weights a query for "flask session 伪造" ranked the PHP
session document first -- it repeats both words far more often -- and the Flask
document, the one that answers the question, never made the top three.
"""
from __future__ import annotations

import pytest

from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.retrieval.router import RetrievalRouter
pytestmark = pytest.mark.skipif(
    (not (PROJECT_ROOT / "knowledge").is_dir() or not (PROJECT_ROOT / "docs" / "knowledge").is_dir()),
    reason="private knowledge corpus is not shipped",
)


@pytest.fixture(scope="module")
def router() -> RetrievalRouter:
    built = RetrievalRouter(Settings.load())
    built.index_all()
    return built


def _files(router: RetrievalRouter, query: str, top_k: int = 3) -> list[str]:
    return [row["source"]["file"] for row in router.retrieve(query, top_k=top_k)]


@pytest.mark.p1
def test_a_flask_session_query_finds_the_flask_document(router: RetrievalRouter):
    for query in ("flask session 伪造",
                  "Flask session cookie 伪造 admin 提权 会话签名",
                  "Flask 会话 伪造 secret"):
        files = _files(router, query)
        assert files, f"no result for {query!r}"
        assert files[0].endswith("flask-session-forgery.md"), (query, files)


@pytest.mark.p1
def test_the_hint_query_for_a_path_traversal_finds_that_table(router: RetrievalRouter):
    # The knowledge hint suggests exactly this query.
    files = _files(router, "路径穿越 文件读取")
    assert files and files[0].endswith("afr-path-traversal.md"), files


@pytest.mark.p1
def test_an_ssrf_query_lands_on_ssrf_material(router: RetrievalRouter):
    for query in ("SSRF 请求头绕过", "SSRF 内网端口"):
        files = _files(router, query)
        assert files, f"no result for {query!r}"
        assert any(name.endswith(("ssrf-techniques.md", "web-ssrf/playbook.md"))
                   for name in files[:2]), (query, files)
