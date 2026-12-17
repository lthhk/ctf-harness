"""Optional reranker: simple cross-encoder-like lexical overlap scoring (design doc §4.7.4)."""
from __future__ import annotations

from typing import Any


class Reranker:
    """Lightweight deterministic reranker. Does not claim semantic understanding;
    score_type is explicitly 'reranker_score' and never mixed with raw retriever scores."""

    def rerank(self, query: str, results: list[dict[str, Any]], top_k: int = 8) -> list[dict[str, Any]]:
        qterms = set(query.lower().split())
        scored = []
        for r in results:
            text = f"{r.get('snippet', '')} {r.get('source', {}).get('file', '')}".lower()
            overlap = sum(1 for t in qterms if t in text) / max(1, len(qterms))
            new = dict(r)
            new["score"] = overlap
            new["score_type"] = "reranker_score"
            new["base_score"] = r.get("score")
            scored.append(new)
        return sorted(scored, key=lambda x: -x["score"])[:top_k]
