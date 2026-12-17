"""Hybrid Retrieval Router: query-type dispatch across four corpora and 4 levels (§4.7.4)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..config import Settings
from .code_graph import CodeGraph
from .embeddings import Embedder
from .graphrag_adapter import LightGraphRAG
from .lexical import LexicalRetriever
from .reranker import Reranker
from .vector import VectorStore


class QueryPlanner:
    """Classify query into retrieval channel. No single RAG to rule them all."""

    @staticmethod
    def classify(query: str) -> str:
        """Pick a channel from an explicit signal only.

        The earlier keyword list contained ordinary words: "入口" (every CTF
        query about an entry point), "关系" and "call" (a substring of
        "callback"/"callable"). Routing those away from the lexical channel is
        wrong; a channel is chosen only when the query says what it wants, and
        a channel that is not enabled falls back to fts anyway.
        """
        q = query.lower()
        if any(k in q for k in ("谁调用", "调用链", "数据流", "谁引用", "depends on",
                                "call graph", "调用图")):
            return "code_graph"
        if any(k in q for k in ("全局总结", "总体规律", "跨文档", "global summary")):
            return "graphrag"
        # "what does this mean" is a semantic question; the length guard keeps a
        # short keyword that merely contains one of these words on the lexical
        # channel, where it belongs.
        if any(k in q for k in ("含义", "什么意思", "概念", "类似", "同义", "原理")) and len(q) > 12:
            return "vector"
        return "fts"


class RetrievalRouter:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or Settings.load()
        idx = self.settings.indexes_root
        rcfg = self.settings.retrieval
        self.enabled = rcfg.get("enabled_layers", {"fts": True})
        self.top_k = int(rcfg.get("top_k", 8))
        fts_path = Path(str(rcfg.get("fts", {}).get("db_path", "fts.sqlite")))
        self.fts = LexicalRetriever(idx / fts_path.name) if self.enabled.get("fts") else None
        ecfg = rcfg.get("embeddings", {})
        self.embedder = Embedder(provider=ecfg.get("provider", "hashing"),
                                 dim=int(ecfg.get("dim", 256)),
                                 model_env=ecfg.get("model_env", "EMBED_MODEL"),
                                 base_env=ecfg.get("base_env", "EMBED_BASE_URL"),
                                 key_env=ecfg.get("key_env", "EMBED_API_KEY"))
        self.vector = VectorStore(idx / "vectors.json", self.embedder) if self.enabled.get("vector") else None
        self.code_graph = CodeGraph(idx / "code_graph.json",
                                    int(rcfg.get("code_graph", {}).get("max_hops", 2))) if self.enabled.get("code_graph") else None
        self.graphrag = LightGraphRAG(idx / "graphrag.json") if self.enabled.get("graphrag") else None
        self.reranker = Reranker() if rcfg.get("reranker", {}).get("enabled") else None
        self._indexed = False

    def index_all(self) -> dict[str, int]:
        """Build all enabled indexes from corpus roots. Idempotent/rebuildable."""
        stats: dict[str, int] = {}
        all_corpora = self.settings.retrieval.get("corpora", {}) or {}
        offline = {str(name) for name in (
            self.settings.retrieval.get("offline_corpora", []) or [])}
        corpora = {name: rel for name, rel in all_corpora.items() if name not in offline}
        root = self.settings.project_root
        if self.fts:
            chunk_cfg = self.settings.retrieval.get("chunk", {}) or {}
            size = int(chunk_cfg.get("size", 800))
            fingerprint = self._source_fingerprint(corpora, root)
            if self.fts.stored_fingerprint() == fingerprint and self.fts.row_count() > 0:
                # Nothing in the corpus changed since the last build. Clearing and
                # rewriting the shared index here is what made every run pay for a
                # rebuild and turned concurrent runs into a write race on one
                # SQLite file.
                stats["fts"] = self.fts.file_count()
            else:
                self.fts.clear()
                n = 0
                for name, rel in corpora.items():
                    n += self.fts.index_tree(root / rel, name, size=size)
                for skill_dir in (root / "skill_registry").rglob("SKILL.yaml"):
                    import yaml
                    from ..models.skill import SkillManifest
                    try:
                        skill = SkillManifest(**(yaml.safe_load(skill_dir.read_text()) or {}))
                        self.fts.index_skill(skill, str(skill_dir.relative_to(root)))
                        n += 1
                    except Exception:  # noqa: BLE001
                        pass
                self.fts.set_fingerprint(fingerprint)
                stats["fts"] = n
        if self.vector:
            chunk_cfg = self.settings.retrieval.get("chunk", {}) or {}
            stats["vector"] = self.vector.build(
                root / all_corpora.get("knowledge_corpus", "knowledge"), "knowledge_corpus",
                chunk_size=int(chunk_cfg.get("size", 800)),
                overlap=int(chunk_cfg.get("overlap", 100)))
        if self.code_graph:
            stats["code_graph"] = self.code_graph.build(root / all_corpora.get("code_corpus", "indexes/code_corpus"))
        if self.graphrag:
            stats["graphrag"] = self.graphrag.build(root / all_corpora.get("knowledge_corpus", "knowledge"))
        self._indexed = True
        return stats

    def _source_fingerprint(self, corpora: dict[str, Any], root: Path) -> str:
        """What the index was built from: every source file's path, size and mtime."""
        import hashlib
        from .lexical import LexicalRetriever

        digest = hashlib.sha256()
        entries: list[tuple[str, int, int]] = []
        offline = sorted(str(name) for name in (
            self.settings.retrieval.get("offline_corpora", []) or []))
        digest.update(f"index_version={LexicalRetriever.INDEX_VERSION}\n".encode("utf-8"))
        digest.update(f"offline={','.join(offline)}\n".encode("utf-8"))
        for _name, rel in sorted(corpora.items()):
            base = root / rel
            if not base.exists():
                continue
            for path in sorted(base.rglob("*")):
                if path.is_file() and path.suffix in (".md", ".py", ".txt", ".yaml"):
                    stat = path.stat()
                    entries.append((str(path.relative_to(root)), stat.st_size, stat.st_mtime_ns))
        for skill_dir in sorted((root / "skill_registry").rglob("SKILL.yaml")):
            stat = skill_dir.stat()
            entries.append((str(skill_dir.relative_to(root)), stat.st_size, stat.st_mtime_ns))
        for rel, size, mtime in entries:
            digest.update(f"{rel}|{size}|{mtime}\n".encode("utf-8"))
        return "sha256:" + digest.hexdigest()

    def document_chunks(self, document_id: str) -> list[dict[str, Any]]:
        """The sections of one document, so a result can be read further."""
        if self.fts is None:
            return []  # the lexical layer is disabled: there is nothing to read
        if not self._indexed:
            self.index_all()
        return self.fts.document_chunks(document_id)

    def index_digest(self) -> str:
        """The digest of the index this run reads."""
        if self.fts is None:
            return "sha256:" + "0" * 64
        if not self._indexed:
            self.index_all()
        chunk_cfg = self.settings.retrieval.get("chunk", {}) or {}
        return self.fts.index_digest(int(chunk_cfg.get("size", 800)))

    def retrieve(self, query: str, corpus: str | None = None, top_k: int | None = None) -> list[dict[str, Any]]:
        if not self._indexed:
            self.index_all()
        top_k = top_k or self.top_k
        channel = QueryPlanner.classify(query)
        results: list[dict[str, Any]] = []

        # The lexical channel answers the question first and within the requested
        # corpus; another corpus must not push the knowledge results out.
        lexical = self.fts.search(query, corpus, top_k) if self.fts else []

        # The other channels keep their own score semantics and are appended, never
        # mixed into the lexical ranking.
        others: list[dict[str, Any]] = []
        if channel == "code_graph" and self.code_graph:
            others.append(self.code_graph.query(query))
        elif channel == "graphrag" and self.graphrag:
            # `query` returns one result dict; extending it walked its keys.
            found = self.graphrag.query(query, top_k)
            others.extend(found if isinstance(found, list) else [found])
        elif channel == "vector" and self.vector:
            others.extend(self.vector.search(query, top_k))

        # Deduplicate by (file, snippet)
        seen: set[str] = set()
        unique = []
        for r in list(lexical) + list(others):
            key = f"{r.get('source', {}).get('file')}|{r.get('snippet', '')[:80]}"
            if key not in seen:
                seen.add(key)
                unique.append(r)
        if self.reranker:
            unique = self.reranker.rerank(query, unique, top_k)
        return unique[:top_k]
