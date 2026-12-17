"""Workspace: confined file operations within runs/<id>/workspace (design doc §4.3)."""
from __future__ import annotations

import os
import re
from pathlib import Path


class PathEscapeError(ValueError):
    """Raised when a path tries to leave the workspace root."""


#: A model can name any file in the workspace, including one it just wrote a
#: gigabyte into. Reading it whole to slice 200 lines out of it is how a run
#: dies of memory rather than of the level.
MAX_READ_BYTES = 4 * 1024 * 1024
MAX_SEARCH_FILE_BYTES = 1 * 1024 * 1024
MAX_SEARCH_FILES = 2000
MAX_SEARCH_LINE_CHARS = 4096
MAX_PATTERN_CHARS = 200


class PatternError(ValueError):
    """The search pattern is not a usable regular expression."""


class Workspace:
    def __init__(self, root: Path):
        self.root = root.resolve()
        (self.root / "scripts").mkdir(parents=True, exist_ok=True)
        (self.root / "output").mkdir(parents=True, exist_ok=True)
        (self.root / "temp").mkdir(parents=True, exist_ok=True)
        (self.root / "attachments").mkdir(parents=True, exist_ok=True)

    def resolve(self, rel: str) -> Path:
        """Resolve a workspace-relative path and reject traversal / symlink escape."""
        rel_path = Path(rel)
        # Reject absolute paths outside workspace explicitly
        candidate = (self.root / rel_path).resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError:
            raise PathEscapeError(f"path escapes workspace: {rel!r}")
        return candidate

    def list(self, rel: str = ".") -> list[dict]:
        target = self.resolve(rel)
        if not target.exists():
            return []
        if target.is_file():
            return [{"name": target.name, "type": "file", "size_bytes": target.stat().st_size}]
        result = []
        for child in sorted(target.iterdir()):
            result.append({
                "name": child.name,
                "type": "dir" if child.is_dir() else "file",
                "size_bytes": 0 if child.is_dir() else child.stat().st_size,
            })
        return result

    def read(self, rel: str, offset: int = 0, limit: int = 200) -> str:
        target = self.resolve(rel)
        if not target.exists() or not target.is_file():
            raise FileNotFoundError(rel)
        size = target.stat().st_size
        with target.open("rb") as fh:
            data = fh.read(MAX_READ_BYTES)
        text = data.decode("utf-8", errors="replace")
        body = "\n".join(text.splitlines()[offset: offset + limit])
        if size > MAX_READ_BYTES:
            body += (f"\n...[文件 {size} 字节，只读了前 {MAX_READ_BYTES} 字节；"
                     "要读后面请分段，或用 workspace.search 定位]")
        return body

    def write(self, rel: str, content: str) -> str:
        target = self.resolve(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return str(target.relative_to(self.root))

    def search(self, pattern: str, rel: str = ".", regex: bool = False) -> list[str]:
        target = self.resolve(rel)
        if target.is_file():
            files = [target]
        else:
            files = [p for p in target.rglob("*") if p.is_file()][:MAX_SEARCH_FILES]
        matches: list[str] = []
        matcher = None
        if regex:
            if len(pattern) > MAX_PATTERN_CHARS:
                raise PatternError(f"正则太长（{len(pattern)} > {MAX_PATTERN_CHARS} 字符）")
            try:
                matcher = re.compile(pattern)
            except re.error as exc:
                # A malformed pattern is the model's mistake and has to come
                # back as a tool error, not as a traceback.
                raise PatternError(f"正则不合法：{exc}") from exc
        for path in files:
            try:
                if path.stat().st_size > MAX_SEARCH_FILE_BYTES:
                    continue
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for lineno, line in enumerate(text.splitlines(), start=1):
                # Bounded on purpose: an unbounded backtracking match on a long
                # line is a way to hang the run.
                scanned = line[:MAX_SEARCH_LINE_CHARS]
                hit = matcher.search(scanned) if matcher else (pattern in scanned)
                if hit:
                    matches.append(f"{path.relative_to(self.root)}:{lineno}:{line[:200]}")
        return matches
