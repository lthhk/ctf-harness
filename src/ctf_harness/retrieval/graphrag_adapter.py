"""Level-3 lightweight GraphRAG: entity-relation extraction over documents (§4.7.4).

NOT Microsoft GraphRAG's community Map-Reduce pipeline. Enabled only for cross-document
relation queries; disabled by default. Each relation keeps source + version.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


class LightGraphRAG:
    ENTITY_RE = re.compile(r"\b([A-Z][A-Za-z0-9_\-]{2,}|[a-z_]+\{[A-Za-z0-9_]+\})\b")

    def __init__(self, index_path: Path, max_entities_per_doc: int = 40):
        self.index_path = index_path
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        self.max_entities = max_entities_per_doc
        self._data: dict[str, Any] = {"entities": {}, "relations": [], "documents": []}
        if self.index_path.exists():
            try:
                self._data = json.loads(self.index_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                # A truncated or hand-edited index must not take the run down;
                # an empty index just means this channel has nothing to add.
                self._data = {"entities": {}, "relations": [], "documents": []}

    def build(self, root: Path) -> int:
        if not root.exists():
            return 0
        entities: dict[str, list[str]] = {}
        relations: list[dict[str, Any]] = []
        documents: list[str] = []
        for path in sorted(root.rglob("*.md")):
            rel = str(path.relative_to(root))
            documents.append(rel)
            text = path.read_text(encoding="utf-8", errors="replace")
            found = list(dict.fromkeys(self.ENTITY_RE.findall(text)))[:self.max_entities]
            for ent in found:
                entities.setdefault(ent, []).append(rel)
            # Co-occurrence edges (marks extractor + low confidence; not asserted fact)
            for i, a in enumerate(found):
                for b in found[i+1:i+4]:
                    relations.append({
                        "from": a, "to": b, "relation": "CO_OCCURS",
                        "source_location": rel, "extractor": "light-graphrag",
                        "confidence": 0.4, "revision": path.stat().st_mtime_ns,
                    })
        self._data = {"entities": entities, "relations": relations, "documents": documents}
        self.index_path.write_text(json.dumps(self._data, ensure_ascii=False), encoding="utf-8")
        return len(documents)

    def query(self, entity: str, top_k: int = 8) -> dict[str, Any]:
        docs = self._data["entities"].get(entity, [])
        rels = [r for r in self._data["relations"]
                if r["from"] == entity or r["to"] == entity][:top_k]
        return {
            "result_id": "RET-GR",
            "corpus": "knowledge_corpus",
            "retrieval_method": "graphrag",
            "source": {"entity": entity, "documents": docs[:top_k]},
            "relation_path": [f"{r['from']} -{r['relation']}-> {r['to']} @ {r['source_location']}" for r in rels],
            "snippet": f"实体 {entity} 出现在 {len(docs)} 篇文档",
            "score": float(min(1.0, len(rels) / max(1, top_k))),
            "score_type": "graphrag_cooccurrence",
        }
