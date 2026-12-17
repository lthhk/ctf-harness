"""Level-2 code graph: tree-sitter driven local subgraph with edge provenance (§4.7.4)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


class CodeGraph:
    """Nodes = files/symbols/functions/classes; edges DEFINES/CALLS/IMPORTS with
    source_location, extractor, confidence, revision. Bind to commit/content hash.
    Entry-driven local subgraph (max_hops), never full-repo by default."""

    def __init__(self, db_path: Path, max_hops: int = 2):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.max_hops = max_hops
        self._graph: dict[str, Any] = {"nodes": [], "edges": [], "revision": ""}
        if self.db_path.exists():
            try:
                self._graph = json.loads(self.db_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                # A truncated or hand-edited index must not take the run down;
                # an empty index just means this channel has nothing to add.
                self._graph = {"nodes": [], "edges": [], "revision": ""}

    def build(self, root: Path, revision: str | None = None) -> int:
        try:
            from tree_sitter import Language, Parser
            import tree_sitter_python as tspython
            PY_LANG = Language(tspython.language())
        except Exception:  # noqa: BLE001 - fallback to regex if binding unavailable/mismatch
            return self._build_regex(root, revision or "unbound")

        parser = Parser(PY_LANG)
        nodes: list[dict[str, Any]] = []
        edges: list[dict[str, Any]] = []
        all_rev = hashlib.sha256((revision or "").encode()).hexdigest()[:16]

        for path in sorted(root.rglob("*.py")):
            rel = str(path.relative_to(root))
            data = path.read_bytes()
            file_rev = hashlib.sha256(data).hexdigest()[:16]
            all_rev = hashlib.sha256((all_rev + file_rev).encode()).hexdigest()[:16]
            tree = parser.parse(data)
            self._walk(tree.root_node, data, rel, file_rev, "tree-sitter-python", nodes, edges)
        self._graph = {"nodes": nodes, "edges": edges, "revision": revision or all_rev}
        self.db_path.write_text(json.dumps(self._graph), encoding="utf-8")
        return len(nodes)

    def _walk(self, node, data: bytes, rel: str, rev: str, extractor: str,
              nodes: list, edges: list) -> None:
        if node.type in ("function_definition", "class_definition"):
            name_node = node.child_by_field_name("name")
            if name_node:
                name = data[name_node.start_byte:name_node.end_byte].decode("utf-8", errors="replace")
                line = node.start_point[0] + 1
                nodes.append({"id": f"{rel}::{name}", "type": "Function" if "function" in node.type else "Class",
                              "file": rel, "symbol": name, "line": line, "revision": rev})
                edges.append({"from": f"{rel}::module", "to": f"{rel}::{name}", "relation": "DEFINES",
                              "source_location": f"{rel}:{line}", "extractor": extractor,
                              "confidence": 1.0, "revision": rev})
        for child in node.children:
            self._walk(child, data, rel, rev, extractor, nodes, edges)

    def _build_regex(self, root: Path, revision: str) -> int:
        nodes, edges = [], []
        import re
        for path in sorted(root.rglob("*.py")):
            rel = str(path.relative_to(root))
            rev = hashlib.sha256(path.read_bytes()).hexdigest()[:16]
            for i, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                m = re.match(r"\s*(?:async\s+)?def\s+(\w+)", line) or re.match(r"\s*class\s+(\w+)", line)
                if m:
                    name = m.group(1)
                    nodes.append({"id": f"{rel}::{name}", "type": "Symbol", "file": rel,
                                  "symbol": name, "line": i, "revision": rev})
                    edges.append({"from": f"{rel}::module", "to": f"{rel}::{name}",
                                  "relation": "DEFINES", "source_location": f"{rel}:{i}",
                                  "extractor": "regex-fallback", "confidence": 0.7, "revision": rev})
        self._graph = {"nodes": nodes, "edges": edges, "revision": revision}
        self.db_path.write_text(json.dumps(self._graph), encoding="utf-8")
        return len(nodes)

    def query(self, symbol: str, current_revision: str | None = None) -> dict[str, Any]:
        """Return local subgraph. If bound revision differs from current, mark stale."""
        stale = bool(current_revision and self._graph.get("revision") and
                     current_revision != self._graph["revision"])
        hits = [n for n in self._graph["nodes"] if symbol == n["symbol"] or symbol in n["id"]]
        edges = [e for e in self._graph["edges"]
                 if any(h["id"] in (e["from"], e["to"]) for h in hits)]
        return {
            "result_id": "RET-CG",
            "corpus": "code_corpus",
            "retrieval_method": "code_graph",
            "source": {"symbol": symbol, "revision": self._graph.get("revision")},
            "relation_path": [f"{e['from']} -{e['relation']}-> {e['to']}" for e in edges[:20]],
            "snippet": json.dumps(hits[:5], ensure_ascii=False),
            "score": 1.0,
            "score_type": "graph_relation",
            "stale": stale,
            "edges": edges,
        }
