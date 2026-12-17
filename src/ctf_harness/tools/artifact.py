"""Artifact Store: SHA-256 content-addressed raw outputs (design doc §4.3.4, §4.8.4)."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from ..models.artifact import Artifact


class ArtifactStore:
    def __init__(self, run_dir: Path, run_id: str):
        self.run_dir = run_dir
        self.run_id = run_id
        self.root = run_dir / "artifacts" / "sha256"
        self.root.mkdir(parents=True, exist_ok=True)
        self._index: dict[str, Artifact] = {}

    def put(self, data: bytes, kind: str, label: str = "") -> tuple[str, Artifact]:
        digest = hashlib.sha256(data).hexdigest()
        path = self.root / digest
        if not path.exists():
            path.write_bytes(data)
        uri = f"artifact://sha256/{digest}"
        artifact = Artifact(
            artifact_id=f"ART-{digest[:8]}",
            uri=uri,
            sha256=digest,
            kind=kind,
            path=str(path.relative_to(self.run_dir)),
            size_bytes=len(data),
            run_id=self.run_id,
        )
        self._index[uri] = artifact
        return uri, artifact

    def get(self, uri: str) -> bytes | None:
        digest = self._uri_to_digest(uri)
        if not digest:
            return None
        path = self.root / digest
        return path.read_bytes() if path.exists() else None

    def artifact(self, uri: str) -> Artifact | None:
        return self._index.get(uri)

    def read_range(
        self,
        uri: str,
        line_range: tuple[int, int] | None = None,
        byte_range: tuple[int, int] | None = None,
        keyword: str | None = None,
    ) -> str:
        data = self.get(uri)
        if data is None:
            return ""
        text = data.decode("utf-8", errors="replace")
        if line_range is not None:
            lines = text.splitlines()
            return "\n".join(lines[line_range[0]:line_range[1]])
        if byte_range is not None:
            return text.encode("utf-8", errors="replace")[byte_range[0]:byte_range[1]].decode("utf-8", errors="replace")
        if keyword is not None:
            return "\n".join(
                line for i, line in enumerate(text.splitlines()) if keyword in line
            )
        return text

    #: A digest is the only thing that may name a file under the artifact root.
    #: Anything else (`../`, an absolute path, a bare name) would let a caller
    #: read outside the run directory.
    _DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")

    @classmethod
    def _uri_to_digest(cls, uri: str) -> str:
        digest = uri.split("sha256/", 1)[-1] if "sha256/" in uri else uri
        return digest if cls._DIGEST_RE.match(digest) else ""

    def all_artifacts(self) -> list[Artifact]:
        return list(self._index.values())
