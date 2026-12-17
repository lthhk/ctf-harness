"""Structured knowledge chunking.

Reference text is indexed by section, not by line: a line-oriented index returns
fences and stray punctuation instead of usable sections. A chunk keeps its heading
path, so a retrieved section can be located in the source document.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")
PUNCTUATION_ONLY = re.compile(r"^[\s\W_]*$", re.UNICODE)
EXAMPLE_MARKER = re.compile(r"(?i)\bflag\{[^}\n]{1,80}\}")


@dataclass(frozen=True)
class KnowledgeChunk:
    chunk_id: str
    document_id: str
    path: str
    corpus: str
    revision: str
    heading_path: list[str] = field(default_factory=list)
    position: int = 0
    text: str = ""
    content_kind: str = "prose"  # prose | code | list
    example_markers: list[str] = field(default_factory=list)
    line_start: int = 1

    def to_row(self) -> tuple[Any, ...]:
        return (self.chunk_id, self.document_id, self.path, self.corpus, self.revision,
                " > ".join(self.heading_path), self.position, self.content_kind,
                " ".join(self.example_markers), self.line_start, self.text)


def document_id_for(path: str) -> str:
    return hashlib.sha256(path.encode("utf-8")).hexdigest()[:16]


def revision_for(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def is_punctuation_only(text: str) -> bool:
    """A chunk that carries no word-like content is never a useful result."""
    stripped = text.strip()
    if not stripped:
        return True
    if PUNCTUATION_ONLY.match(stripped):
        return True
    words = re.findall(r"[A-Za-z0-9\u4e00-\u9fff]{2,}", stripped)
    return len(words) == 0


def _kind_of(block: str) -> str:
    lines = block.splitlines()
    if lines and FENCE.match(lines[0]):
        return "code"
    if all(line.lstrip().startswith(("-", "*", "+", "1.")) for line in lines if line.strip()):
        return "list"
    return "prose"


def _sections(text: str) -> list[tuple[list[str], list[tuple[int, str]], int]]:
    """Split into (heading_path, numbered_lines, first_line_number) sections."""
    sections: list[tuple[list[str], list[tuple[int, str]], int]] = []
    heading_path: list[str] = []
    buffer: list[tuple[int, str]] = []
    start = 1
    in_fence = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        if FENCE.match(line):
            in_fence = not in_fence
        match = None if in_fence else HEADING.match(line)
        if match:
            if buffer:
                sections.append((list(heading_path), buffer, start))
                buffer = []
            level = len(match.group(1))
            title = match.group(2).strip()
            heading_path = heading_path[: level - 1] + [title]
            start = lineno + 1
            continue
        buffer.append((lineno, line))
    if buffer:
        sections.append((list(heading_path), buffer, start))
    return sections


def _paragraphs(lines: list[tuple[int, str]]) -> list[tuple[str, str, int, int]]:
    """Split a section into (kind, text, start_line, end_line); fenced code stays whole."""
    blocks: list[tuple[str, str, int, int]] = []
    current: list[tuple[int, str]] = []
    current_kind = "prose"
    in_fence = False
    for lineno, line in lines:
        if FENCE.match(line):
            in_fence = not in_fence
            current.append((lineno, line))
            continue
        if not in_fence and not line.strip():
            if current:
                blocks.append((current_kind, "\n".join(text for _, text in current).strip(),
                               current[0][0], current[-1][0]))
                current = []
                current_kind = "prose"
            continue
        if not current:
            current_kind = _kind_of(line)
        current.append((lineno, line))
    if current:
        blocks.append((current_kind, "\n".join(text for _, text in current).strip(),
                       current[0][0], current[-1][0]))
    return blocks


def chunk_markdown(text: str, *, path: str = "", corpus: str = "", revision: str = "",
                   size: int = 800,
                   atomic_heading: re.Pattern[str] | None = None) -> list[KnowledgeChunk]:
    """Chunk a Markdown document by section and paragraph.

    Every chunk is a verbatim slice of the source: it carries the line range it
    came from, so a result can be located and re-read in the original document.
    When ``atomic_heading`` matches a section heading, that whole section stays
    in one chunk instead of being merged with neighbouring paragraphs.
    """
    doc_id = document_id_for(path or "document")
    all_lines = text.splitlines()
    fallback_heading = [path.rsplit("/", 1)[-1]] if path else []
    chunks: list[KnowledgeChunk] = []
    position = 0

    def make(heading_path: list[str], kind: str, body: str, start: int, end: int) -> None:
        nonlocal position
        position += 1
        heading = heading_path or fallback_heading
        chunks.append(KnowledgeChunk(
            chunk_id=f"{doc_id}:{position:04d}",
            document_id=doc_id,
            path=path,
            corpus=corpus,
            revision=revision,
            heading_path=list(heading),
            position=position,
            text=body,
            content_kind=kind,
            example_markers=sorted({m.group(0) for m in EXAMPLE_MARKER.finditer(body)}),
            line_start=start,
        ))

    for heading_path, lines, first_line in _sections(text):
        if atomic_heading is not None and heading_path and atomic_heading.match(heading_path[-1]):
            if lines:
                start = lines[0][0]
                end = lines[-1][0]
                body = "\n".join(all_lines[start - 1:end])
                if body.strip() and not is_punctuation_only(body):
                    make(heading_path, _kind_of(body), body, start, end)
            continue
        blocks = _paragraphs(lines)
        pending: list[tuple[str, str, int, int]] = []
        pending_len = 0

        def flush() -> None:
            nonlocal pending, pending_len
            if not pending:
                return
            start = pending[0][2]
            end = pending[-1][3]
            body = "\n".join(all_lines[start - 1:end])
            if body.strip() and not is_punctuation_only(body):
                make(heading_path, pending[0][0], body, start, end)
            pending = []
            pending_len = 0

        for kind, block, start, end in blocks:
            if not block.strip() or is_punctuation_only(block):
                continue
            if len(block) > size:
                # A code block is never split; it becomes its own chunk.
                flush()
                make(heading_path, kind, "\n".join(all_lines[start - 1:end]), start, end)
                continue
            if pending and pending_len + len(block) + 2 > size:
                flush()
            pending.append((kind, block, start, end))
            pending_len += len(block) + 2
        flush()
    return chunks


