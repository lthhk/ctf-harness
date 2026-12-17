"""Level-1 vector retriever: numpy local index, chunked with source metadata (§4.7.4)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .embeddings import Embedder


class VectorStore:
    def __init__(self, index_path: Path, embedder: Embedder):
        self.index_path = index_path
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        self.embedder = embedder
        self._chunks: list[dict[str, Any]] = []
        self._vectors: np.ndarray | None = None
        if self.index_path.exists():
            self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # A truncated or hand-edited index must not take the run down; an
            # empty index just means this channel has nothing to add.
            self._chunks = []
            self._vectors = None
            return
        self._chunks = data.get("chunks", [])
        vecs = np.array(data.get("vectors", []), dtype=np.float32)
        self._vectors = vecs if vecs.size else None

    def build(self, root: Path, corpus: str, chunk_size: int = 800, overlap: int = 100) -> int:
        if not root.exists():
            return 0
        texts: list[str] = []
        chunks: list[dict[str, Any]] = []
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix not in (".md", ".py", ".txt"):
                continue
            data = path.read_bytes()
            text = data.decode("utf-8", errors="replace")
            rel = str(path.relative_to(root))
            import hashlib
            rev = hashlib.sha256(data).hexdigest()[:16]
            for i in range(0, len(text), max(1, chunk_size - overlap)):
                piece = text[i:i + chunk_size]
                if not piece.strip():
                    continue
                texts.append(piece)
                chunks.append({
                    "path": rel, "corpus": corpus, "revision": rev,
                    "chunk_start": i, "chunk_end": i + len(piece),
                    "snippet": piece[:300],
                })
        if not texts:
            return 0
        self._chunks = chunks
        self._vectors = self.embedder.embed(texts)
        self._save()
        return len(chunks)

    def _save(self) -> None:
        self.index_path.write_text(json.dumps({
            "chunks": self._chunks,
            "vectors": self._vectors.tolist() if self._vectors is not None else [],
        }), encoding="utf-8")

    def search(self, query: str, top_k: int = 8) -> list[dict[str, Any]]:
        if self._vectors is None or not self._chunks:
            return []
        q = self.embedder.embed([query])[0]
        scores = self._vectors @ q
        idxs = np.argsort(-scores)[:top_k]
        results = []
        for i in idxs:
            c = self._chunks[int(i)]
            results.append({
                "result_id": f"RET-V{len(results)+1:03d}",
                "corpus": c["corpus"],
                "retrieval_method": "vector",
                "source": {"file": c["path"], "revision": c["revision"],
                           "line_start": c["chunk_start"], "line_end": c["chunk_end"]},
                "relation_path": [],
                "snippet": c["snippet"],
                "score": float(scores[int(i)]),
                "score_type": "cosine_score",
            })
        return results
