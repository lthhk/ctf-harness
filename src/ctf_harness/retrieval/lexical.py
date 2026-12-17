"""Level-0 lexical/FTS retriever using SQLite FTS5 (design doc §4.7.4)."""
from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path
from typing import Any

from ..models.skill import SkillManifest
from .chunking import (KnowledgeChunk, chunk_markdown, document_id_for, is_punctuation_only,
                       revision_for)


class LexicalRetriever:
    """SQLite FTS5/BM25 over knowledge/skill/code text. Every result carries source
    path, line numbers and corpus version so it can be verified against the original."""

    INDEX_VERSION = "chunk-v3"
    _LESSON_HEADING = re.compile(r"^L-[0-9a-fA-F]{6,}$")

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path))
        # The index holds structured chunks, not lines: a line-oriented index
        # returns fences and stray punctuation instead of usable sections.
        self._conn.execute("DROP TABLE IF EXISTS docs")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        self._conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5("
            "chunk_id UNINDEXED, document_id UNINDEXED, path, corpus, revision, heading_path, "
            "position UNINDEXED, content_kind UNINDEXED, example_markers UNINDEXED, "
            "line_start UNINDEXED, content, tokenize='unicode61')"
        )
        self._conn.commit()

    def index_file(self, root: Path, rel: str, corpus: str, *, size: int = 800) -> None:
        path = (root / rel).resolve()
        try:
            path.relative_to(root.resolve())
        except ValueError:
            return
        if not path.is_file():
            return
        data = path.read_bytes()
        revision = revision_for(data)
        text = data.decode("utf-8", errors="replace")
        # Remove existing rows for this path (handles delete/move/rename cleanup).
        self._conn.execute("DELETE FROM chunks WHERE path=? AND corpus=?", (rel, corpus))
        atomic = self._LESSON_HEADING if (
            corpus == "seed_corpus"
            and Path(rel).name.startswith("lessons-")
            and Path(rel).suffix == ".md"
        ) else None
        for chunk in chunk_markdown(text, path=rel, corpus=corpus, revision=revision,
                                    size=size, atomic_heading=atomic):
            self._conn.execute(
                "INSERT INTO chunks(chunk_id, document_id, path, corpus, revision, heading_path, "
                "position, content_kind, example_markers, line_start, content) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                chunk.to_row(),
            )
        self._conn.commit()

    def index_tree(self, root: Path, corpus: str, suffixes: tuple[str, ...] = (".md", ".py", ".txt", ".yaml"),
                   *, size: int = 800) -> int:
        if not root.exists():
            return 0
        count = 0
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix in suffixes:
                self.index_file(root, str(path.relative_to(root)), corpus, size=size)
                count += 1
        return count

    # ---------- rebuild bookkeeping ----------
    def row_count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0])

    def file_count(self) -> int:
        """How many source files the index holds, the unit `index_tree` reports."""
        return int(self._conn.execute(
            "SELECT COUNT(DISTINCT path || '|' || corpus) FROM chunks").fetchone()[0])

    def stored_fingerprint(self) -> str:
        row = self._conn.execute("SELECT value FROM meta WHERE key='source_fingerprint'").fetchone()
        return str(row[0]) if row else ""

    def set_fingerprint(self, value: str) -> None:
        self._conn.execute(
            "INSERT INTO meta(key, value) VALUES('source_fingerprint', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (value,))
        self._conn.commit()

    def document_chunks(self, document_id: str) -> list[dict[str, Any]]:
        """The chunks of one document, in reading order."""
        rows = self._conn.execute(
            "SELECT chunk_id, path, corpus, revision, heading_path, position, content_kind, "
            "example_markers, line_start, content FROM chunks WHERE document_id=? "
            "ORDER BY position", (document_id,)).fetchall()
        return [{
            "chunk_id": row[0], "file": row[1], "corpus": row[2], "revision": row[3],
            "heading_path": [part for part in (row[4] or "").split(" > ") if part],
            "position": row[5], "content_kind": row[6],
            "line_start": row[8], "text": row[9],
        } for row in rows]

    def index_digest(self, chunk_size: int = 800) -> str:
        """A digest of the index content plus the chunking configuration.

        Two runs with the same digest read the same index; a different digest
        means the corpus or the chunking changed.
        """
        rows = self._conn.execute(
            "SELECT path, corpus, revision, COUNT(*) FROM chunks "
            "GROUP BY path, corpus, revision ORDER BY path, corpus").fetchall()
        digest = hashlib.sha256()
        digest.update(f"{self.INDEX_VERSION}|{chunk_size}\n".encode("utf-8"))
        for path, corpus, revision, count in rows:
            digest.update(f"{corpus}|{path}|{revision}|{count}\n".encode("utf-8"))
        return "sha256:" + digest.hexdigest()

    def clear(self) -> None:
        """Remove stale rows when the configured corpus layout changes."""
        self._conn.execute("DELETE FROM chunks")
        self._conn.commit()

    def index_skill(self, skill: SkillManifest, rel: str) -> None:
        text = f"{skill.name} {skill.version} {' '.join(skill.tags)} " \
               f"{skill.problem_pattern} {' '.join(skill.trigger_conditions)} " \
               f"{' '.join(skill.common_traps)}"
        self._conn.execute("DELETE FROM chunks WHERE path=? AND corpus='skill_corpus'", (rel,))
        chunk = KnowledgeChunk(
            chunk_id=f"skill:{skill.name}", document_id=document_id_for(rel), path=rel,
            corpus="skill_corpus", revision=skill.version, heading_path=[skill.name],
            position=1, text=text, content_kind="prose",
        )
        self._conn.execute(
            "INSERT INTO chunks(chunk_id, document_id, path, corpus, revision, heading_path, "
            "position, content_kind, example_markers, line_start, content) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            chunk.to_row(),
        )
        self._conn.commit()

    def search(self, query: str, corpus: str | None = None, top_k: int = 8) -> list[dict[str, Any]]:
        # Escape FTS5 query terms to avoid syntax errors from model-generated queries.
        terms = [t for t in query.replace('"', " ").split() if t]
        if not terms:
            return []
        def run(query: str) -> list[Any]:
            sql = (
                "SELECT chunk_id, document_id, path, corpus, revision, heading_path, position, "
                "content_kind, example_markers, line_start, content, "
                # Column weights, in table order: a term that appears in the
                # file name or the section heading says what the document is
                # about, while the same term repeated in the body only says it
                # mentions it.  Without this a query for "flask session 伪造"
                # ranked the PHP session document first -- it repeats both
                # words far more often -- and the Flask document, which is the
                # one that answers the question, never made the top three.
                "bm25(chunks, 0.0, 0.0, 4.0, 0.0, 0.0, 8.0, 0.0, 0.0, 0.0, 0.0, 1.0) AS score "
                "FROM chunks WHERE chunks MATCH ?"
            )
            params: list[Any] = [query]
            if corpus:
                sql += " AND corpus=?"
                params.append(corpus)
            sql += " ORDER BY score LIMIT ?"
            params.append(top_k * 3)
            return self._conn.execute(sql, params).fetchall()

        # Exact AND matching is precise but brittle for Chinese/compound
        # queries. Fall back to OR matching so the full corpus is discoverable.
        rows = run(" AND ".join(f'"{t}"' for t in terms[:8]))
        if not rows and len(terms) > 1:
            rows = run(" OR ".join(f'"{t}"' for t in terms[:8]))
        results: list[dict[str, Any]] = []
        for row in rows:
            content = row[10] or ""
            if is_punctuation_only(content):
                continue  # a fence or a stray bracket is not a usable section
            heading_path = [part for part in (row[5] or "").split(" > ") if part]
            results.append({
                "result_id": f"RET-{len(results)+1:03d}",
                "corpus": row[3],
                "retrieval_method": "fts",
                "source": {
                    "file": row[2],
                    "revision": row[4],
                    "line_start": row[9],
                    # A chunk is a verbatim slice of lines, so the range ends
                    # where its newlines end. Reading line_start twice reported a
                    # one-line range for every result.
                    "line_end": int(row[9]) + content.count("\n"),
                    "document_id": row[1],
                    "chunk_id": row[0],
                    "heading_path": heading_path,
                    "content_kind": row[7],
                },
                "relation_path": heading_path,
                "snippet": content,
                "score": float(row[11]),
                "score_type": "bm25_score",
            })
            if len(results) >= top_k:
                break
        return results
