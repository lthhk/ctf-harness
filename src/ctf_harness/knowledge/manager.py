"""Load task-relevant knowledge from the full docs corpus and Skill references.

Knowledge is reference material, not executable instructions. Every snippet
keeps its source path so the Agent can verify it against the original file.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Iterable

import yaml

from ..adapters.local_dir import LoadedChallenge
from ..config import Settings
from ..evolution.lesson import content_terms
from ..reference_guard import flag_unrunnable_code, redact_examples
from ..retrieval.chunking import document_id_for


@dataclass(frozen=True)
class KnowledgeSnippet:
    source: str
    text: str
    score: float = 0.0
    title: str = ""
    document_id: str = ""
    chunk_id: str = ""
    lesson_id: str = ""
    kind: str = "knowledge"

    def render(self) -> str:
        # The chunk id makes the section locatable: the same text can be read
        # again from the artifact of this lookup.
        locator = f"#{self.chunk_id}" if self.chunk_id else ""
        return f"[knowledge:{self.source}{locator}]\n{self.text.strip()}"


_LESSON_SOURCE_RE = re.compile(r"^(?:knowledge/)?[^/]+/lessons-[^/]+\.md$")
_LESSON_HEADING_RE = re.compile(r"^##\s+(L-[0-9a-fA-F]{6,})\s*$", re.MULTILINE)
_LESSON_ID_RE = re.compile(r"^L-[0-9a-fA-F]{6,}$")
_LESSON_BULLET_RE = re.compile(r"^\s*-\s*([^：:]+)[：:]\s*(.*)$")
_FRONTMATTER_SCENE_RE = re.compile(r"(?m)^scene:\s*[\"']?([^\"'\n]+)")


def _lesson_id_from_headings(headings: Iterable[Any]) -> str:
    for heading in headings or []:
        value = str(heading or "").strip()
        if _LESSON_ID_RE.match(value):
            return value
    return ""


def _is_experience_source(source: str) -> bool:
    return bool(_LESSON_SOURCE_RE.match(str(source or "").replace("\\", "/")))


def _lesson_scene(source: str, text: str) -> str:
    match = _FRONTMATTER_SCENE_RE.search(text or "")
    if match:
        return match.group(1).strip()
    stem = Path(source).stem
    return stem[len("lessons-"):] if stem.startswith("lessons-") else stem


def _parse_experience_blocks(source: str, text: str) -> list[dict[str, Any]]:
    """Split one generated lessons-*.md file into its individual L- blocks."""
    matches = list(_LESSON_HEADING_RE.finditer(text or ""))
    scene = _lesson_scene(source, text or "")
    blocks: list[dict[str, Any]] = []
    for index, match in enumerate(matches):
        start = match.start()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if not body:
            continue
        fields: dict[str, Any] = {
            "lesson_id": match.group(1),
            "source": source,
            "scene": scene,
            "text": body,
            "confidence": 0.0,
        }
        for line in text[match.end():end].splitlines():
            bullet = _LESSON_BULLET_RE.match(line)
            if not bullet:
                continue
            key, value = bullet.group(1).strip(), bullet.group(2).strip()
            if key.startswith("线索"):
                fields["cue"] = value
            elif key == "经验":
                fields["lesson"] = value
            elif key.startswith("下一步"):
                fields["next_step"] = value
            elif key == "置信度":
                try:
                    fields["confidence"] = float(value)
                except ValueError:
                    pass
        if fields.get("cue") or fields.get("lesson"):
            blocks.append(fields)
    return blocks


class KnowledgeManager:
    """Select a bounded, source-labelled knowledge set for a Run."""

    def __init__(
        self,
        settings: Settings | None = None,
        retrieval_router: Any = None,
        skill_registry_root: Path | None = None,
        # A ready-to-run script is the whole point of a technique document: cut
        # it in the middle and the model completes the gap with a
        # "# ... the rest omitted" comment, which runs and prints nothing.
        max_chars_per_snippet: int = 4000,
    ):
        self.settings = settings or Settings.load()
        self.project_root = self.settings.project_root
        self.retrieval = retrieval_router
        self.skill_registry_root = skill_registry_root or (
            self.project_root / "skill_registry"
        )
        self.max_chars_per_snippet = max_chars_per_snippet

    def load_for_task(
        self,
        loaded: LoadedChallenge,
        selected_skills: list[str] | None = None,
        query: str | None = None,
        max_snippets: int = 6,
    ) -> list[KnowledgeSnippet]:
        snippets: list[KnowledgeSnippet] = []
        snippets.extend(self._load_skill_refs(selected_skills or []))

        query_text = query or " ".join(
            [loaded.spec.title, loaded.description_text, " ".join(loaded.spec.category_hints)]
        )
        snippets.extend(self._load_docs(query_text, loaded.spec.category_hints))

        if self.retrieval is not None:
            try:
                for result in self.retrieval.retrieve(query_text, top_k=max_snippets):
                    if result.get("corpus") not in ("knowledge_corpus", "seed_corpus"):
                        continue
                    source = result.get("source", {})
                    source_file = source.get("file", source.get("entity", ""))
                    text = result.get("snippet", "")
                    if source_file and text:
                        heading = [str(part) for part in (source.get("heading_path") or []) if part]
                        snippets.append(
                            KnowledgeSnippet(
                                source=str(source_file),
                                text=str(text)[: self.max_chars_per_snippet],
                                score=float(result.get("score", 0.0)),
                                title=" > ".join(heading) if heading else "",
                                document_id=str(source.get("document_id", "")),
                                chunk_id=str(source.get("chunk_id", "")),
                                lesson_id=_lesson_id_from_headings(heading),
                                kind="experience" if _lesson_id_from_headings(heading) else "knowledge",
                            )
                        )
            except Exception:  # noqa: BLE001 - retrieval is optional
                pass

        snippets = [replace(s, text=flag_unrunnable_code(redact_examples(s.text))) for s in snippets]
        deduped: dict[str, KnowledgeSnippet] = {}
        for snippet in snippets:
            key = f"{snippet.source}|{snippet.text[:120]}"
            if key not in deduped:
                deduped[key] = snippet
        ordered = sorted(deduped.values(), key=lambda item: item.score, reverse=True)
        return ordered[:max_snippets]

    def catalog_for_task(
        self,
        loaded: LoadedChallenge,
        selected_skills: list[str] | None = None,
        query: str | None = None,
        max_snippets: int = 8,
    ) -> list[dict[str, Any]]:
        """A compact resource directory for the Prepare phase.

        The catalog names the sources; the model asks for the content with
        knowledge.lookup when it needs it. Nothing is loaded into the context
        every turn.
        """
        snippets = self.load_for_task(loaded, selected_skills, query, max_snippets)
        catalog: list[dict[str, Any]] = []
        seen: set[str] = set()

        def add(source: str, title: str) -> None:
            if source in seen:
                return
            seen.add(source)
            catalog.append({
                "source": source,
                "title": title[:120],
                "hint": f"用 knowledge.lookup 查询「{_query_hint(source)}」以获取内容",
            })

        for snippet in snippets:
            add(snippet.source, snippet.title or _title_of(snippet.text, snippet.source))

        # The directory of a family is browsable: the symptom decides the
        # topic, and the text is fetched on demand. Ranking the family down to
        # a few documents would hide the one the model needs.
        family = {"web", "pwn", "crypto", "reverse", "misc"}
        wanted = {str(h).lower() for h in loaded.spec.category_hints} & family
        if wanted:
            for item in self.documents():
                name = f"{item['source']} {item.get('title', '')}".lower()
                if not any(token in name for token in wanted):
                    continue
                add(str(item["source"]), str(item.get("title") or item["source"]))
        return catalog

    def lookup(self, query: str, top_k: int = 3) -> list[KnowledgeSnippet]:
        """On-demand knowledge lookup for the knowledge.lookup tool."""
        if self.retrieval is not None:
            try:
                results = self.retrieval.retrieve(query, top_k=top_k)
                snippets = []
                for result in results:
                    if result.get("corpus") not in ("knowledge_corpus", "seed_corpus"):
                        continue
                    source = result.get("source", {})
                    source_file = source.get("file", source.get("entity", ""))
                    text = result.get("snippet", "")
                    if source_file and text:
                        heading = [str(part) for part in (source.get("heading_path") or []) if part]
                        lesson_id = _lesson_id_from_headings(heading)
                        snippets.append(
                            KnowledgeSnippet(
                                source=str(source_file),
                                text=str(text)[: self.max_chars_per_snippet],
                                score=float(result.get("score", 0.0)),
                                title=" > ".join(heading) if heading else "",
                                document_id=str(source.get("document_id", "")),
                                chunk_id=str(source.get("chunk_id", "")),
                                lesson_id=lesson_id,
                                kind="experience" if lesson_id else "knowledge",
                            )
                        )
                if snippets:
                    return [replace(s, text=flag_unrunnable_code(redact_examples(s.text))) for s in snippets[:top_k]]
            except Exception:  # noqa: BLE001
                pass
        return [replace(s, text=flag_unrunnable_code(redact_examples(s.text)))
                for s in self._load_docs(query, [])[:top_k]]

    def retrieve_experiences(
        self,
        query: str,
        *,
        scenes: list[str] | None = None,
        limit: int = 3,
        exclude: Iterable[str] | None = None,
    ) -> list[KnowledgeSnippet]:
        """Select a small, scene-aware set of promoted lessons.

        Promoted lessons are stored as individual ``## L-...`` blocks in
        ``knowledge/<category>/lessons-<scene>.md``.  The lexical index is used
        when available, and the files themselves are the source of truth, so
        retrieval still works without an index.  Selection is bounded and
        deduplicated by stable lesson id.
        """
        try:
            wanted = max(0, int(limit))
        except (TypeError, ValueError):
            wanted = 0
        if not wanted:
            return []
        skipped = {str(item) for item in (exclude or []) if str(item).strip()}
        scene_set = {str(item).strip().lower() for item in (scenes or []) if str(item).strip()}

        blocks: list[dict[str, Any]] = []
        for path in sorted((self.project_root / "knowledge").glob("*/lessons-*.md")):
            try:
                source = path.relative_to(self.project_root).as_posix()
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for block in _parse_experience_blocks(source, text):
                if block["lesson_id"] in skipped:
                    continue
                body = f"{block.get('cue', '')} {block.get('lesson', '')} {block.get('next_step', '')}"
                block["terms"] = content_terms(body)
                block["cue_terms"] = content_terms(str(block.get("cue", "")))
                blocks.append(block)
        if not blocks:
            return []

        indexed: dict[str, dict[str, Any]] = {}
        search_query = (query or "").strip() or " ".join(sorted(scene_set))
        if self.retrieval is not None and search_query:
            try:
                results = self.retrieval.retrieve(
                    search_query, corpus="seed_corpus",
                    top_k=max(12, wanted * 6),
                )
                for result in results:
                    if result.get("corpus") != "seed_corpus":
                        continue
                    source = result.get("source") or {}
                    source_file = str(source.get("file") or "")
                    if not _is_experience_source(source_file):
                        continue
                    lesson_id = _lesson_id_from_headings(source.get("heading_path") or [])
                    if lesson_id and lesson_id not in skipped:
                        indexed[lesson_id] = result
            except Exception:  # noqa: BLE001 - direct file ranking remains available
                indexed = {}

        query_terms = content_terms(search_query)
        doc_freq: dict[str, int] = {}
        for block in blocks:
            for term in block["terms"]:
                doc_freq[term] = doc_freq.get(term, 0) + 1
        total = max(1, len(blocks))

        def idf(term: str) -> float:
            return math.log((total + 1) / (doc_freq.get(term, 0) + 1)) + 1.0

        ranked: list[tuple[float, float, dict[str, Any]]] = []
        for block in blocks:
            shared = query_terms & block["terms"]
            scene_match = str(block.get("scene", "")).lower() in scene_set
            indexed_hit = indexed.get(block["lesson_id"])
            if not shared and not scene_match and indexed_hit is None:
                continue
            score = sum(idf(term) for term in shared)
            if scene_match:
                score += 3.0
            if indexed_hit is not None:
                score += 1.5
            if shared and (shared & block["cue_terms"]):
                score += 0.5
            confidence = max(0.0, min(1.0, float(block.get("confidence") or 0.0)))
            score += confidence * 0.2
            if score <= 0:
                continue
            ranked.append((score, confidence, block))
        ranked.sort(key=lambda item: (-item[0], -item[1], item[2]["lesson_id"]))

        out: list[KnowledgeSnippet] = []
        for score, _confidence, block in ranked[:wanted]:
            source = str(block["source"])
            hit = indexed.get(block["lesson_id"]) or {}
            source_meta = hit.get("source") or {}
            corpus_rel = source[len("knowledge/"):] if source.startswith("knowledge/") else source
            out.append(KnowledgeSnippet(
                source=source,
                text=flag_unrunnable_code(redact_examples(str(block["text"])))[
                    : self.max_chars_per_snippet
                ],
                score=round(score, 4),
                title=f"{block.get('scene', '')} · {block['lesson_id']}".strip(" ·"),
                document_id=str(source_meta.get("document_id") or document_id_for(corpus_rel)),
                chunk_id=str(source_meta.get("chunk_id") or ""),
                lesson_id=str(block["lesson_id"]),
                kind="experience",
            ))
        return out

    def documents(self) -> list[dict[str, Any]]:
        """The knowledge catalogue: the documents that exist, without a score.

        Browsing and searching are different operations. A catalogue entry has
        no relevance, so it carries no score at all.
        """
        roots = [self.project_root / "docs" / "knowledge", self.project_root / "knowledge"]
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for root in roots:
            if not root.is_dir():
                continue
            for path in sorted(root.rglob("*.md")):
                rel = path.relative_to(self.project_root).as_posix()
                if rel in seen:
                    continue
                seen.add(rel)
                text = path.read_text(encoding="utf-8", errors="replace")
                items.append({
                    "source": rel,
                    # The file name carries the topic; the first heading of
                    # these documents is often the same for all of them.
                    "title": path.stem,
                    "heading": _title_of(text, rel),
                    "size_bytes": path.stat().st_size,
                    "document_id": rel,
                })
        return items

    def read_document(self, document_id: str, chunk_id: str | None = None,
                      span: int = 1) -> list[KnowledgeSnippet]:
        """The sections of one document around a chunk: a result can be read further."""
        if self.retrieval is None:
            return []
        try:
            chunks = self.retrieval.document_chunks(document_id)
        except Exception:  # noqa: BLE001 - reading further is optional
            return []
        if not chunks:
            return []
        index = next((i for i, chunk in enumerate(chunks) if chunk["chunk_id"] == chunk_id), 0)
        start = max(0, index - span)
        end = min(len(chunks), index + span + 1)
        snippets: list[KnowledgeSnippet] = []
        for chunk in chunks[start:end]:
            snippets.append(KnowledgeSnippet(
                source=str(chunk["file"]),
                text=flag_unrunnable_code(redact_examples(str(chunk["text"])))[: self.max_chars_per_snippet],
                title=" > ".join(chunk.get("heading_path") or []),
                document_id=document_id,
                chunk_id=str(chunk["chunk_id"]),
            ))
        return snippets

    def _load_skill_refs(self, skill_names: list[str]) -> list[KnowledgeSnippet]:
        snippets: list[KnowledgeSnippet] = []
        for name in skill_names:
            manifest_path = self.skill_registry_root / name / "SKILL.yaml"
            if not manifest_path.is_file():
                continue
            try:
                manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001
                continue
            for ref in manifest.get("knowledge_refs", []) or []:
                path = self._resolve_ref(str(ref))
                if path is None:
                    continue
                text = self._read_excerpt(path)
                if text:
                    snippets.append(
                        KnowledgeSnippet(
                            source=str(path.relative_to(self.project_root)),
                            text=text,
                            score=10.0,
                        )
                    )
        return snippets

    def _load_docs(self, query: str, category_hints: list[str]) -> list[KnowledgeSnippet]:
        # Both retrievable corpora: curated docs and the per-category seed knowledge.
        roots = [self.project_root / "docs" / "knowledge", self.project_root / "knowledge"]
        query_terms = set(self._terms(query))
        category_terms = set(self._terms(" ".join(category_hints)))
        scored: list[tuple[float, Path]] = []
        for path in sorted(p for root in roots if root.is_dir() for p in root.rglob("*.md")):
            name = path.relative_to(self.project_root).as_posix().lower()
            score = 0.0
            if any(term in name for term in category_terms):
                score += 6.0
            text = path.read_text(encoding="utf-8", errors="replace").lower()
            score += sum(1.0 for term in query_terms if term in text)
            if score > 0:
                scored.append((score, path))
        scored.sort(key=lambda item: (-item[0], item[1].name))
        snippets: list[KnowledgeSnippet] = []
        for score, path in scored[:3]:
            text = self._read_excerpt(path)
            if text:
                snippets.append(
                    KnowledgeSnippet(
                        source=str(path.relative_to(self.project_root)),
                        text=text,
                        score=score,
                    )
                )
        return snippets

    def _resolve_ref(self, ref: str) -> Path | None:
        path = Path(ref)
        candidates = [self.project_root / path]
        if path.parts and path.parts[0] != "docs":
            candidates.append(self.project_root / "docs" / path)
        for candidate in candidates:
            try:
                resolved = candidate.resolve()
                resolved.relative_to(self.project_root.resolve())
            except ValueError:
                continue
            if resolved.is_file():
                return resolved
        return None

    def _read_excerpt(self, path: Path) -> str:
        """Read a knowledge document without cutting a line in half.

        A cut in the middle of a line loses the end of a command, a payload
        or a script - and a snippet that ends in ".dec" is worse than no
        snippet: the model tries it and fails for the wrong reason.  The cut
        falls on a line boundary, and a code block is never cut at all when
        it can be kept whole.
        """
        text = path.read_text(encoding="utf-8", errors="replace")
        if len(text) <= self.max_chars_per_snippet:
            return text
        cut = text[: self.max_chars_per_snippet]
        newline = cut.rfind("\n")
        if newline > 0:
            cut = cut[:newline]
        # If the cut landed inside a fenced code block, close the fence so the
        # remaining text is still valid markdown.
        fences = cut.count("```")
        if fences % 2 == 1:
            cut += "\n```"
        return cut + "\n...[knowledge excerpt truncated]"

    @staticmethod
    def _terms(text: str) -> list[str]:
        return [
            term.lower()
            for term in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}|[\u4e00-\u9fff]{2,}", text)
        ]


def _title_of(text: str, source: str) -> str:
    """A readable document title: the first heading, never front matter."""
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped == "---":
            continue
        if stripped.startswith("#"):
            return stripped.lstrip("#").strip()[:120]
        return stripped[:120]
    return Path(source).name


def _query_hint(source: str) -> str:
    """A query that finds this source again through knowledge.lookup."""
    name = Path(source).stem.replace("_", " ").replace("-", " ")
    return name or source
