"""Provenance of the code and the environment a run was executed with.

The manifest records what the run was executed with: the source revision (or a
content digest when the revision is unknown), the dependency lock digest and the
interpreter version. Nothing here is guessed.
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

LOCK_FILE = "requirements.lock"


def _digest_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


#: What a run's behaviour actually comes from: the code, the policy and model
#: configuration, the tool registry and the skill bodies.
SOURCE_GLOBS = (("src", "*.py"), ("config", "*.yaml"), ("registry", "*.yaml"),
                ("skill_registry", "*.yaml"), ("skill_registry", "*.md"))


def source_digest(root: Path) -> str:
    """A digest of the source tree; used when no revision is available.

    Configuration, the tool registry and the skill bodies change what a run does
    as much as the code does, so a digest over `src/**/*.py` alone called two
    differently-configured runs identical.
    """
    digest = hashlib.sha256()
    paths: list[Path] = []
    for directory, pattern in SOURCE_GLOBS:
        base = root / directory
        if base.is_dir():
            paths.extend(base.rglob(pattern))
    for path in sorted(set(paths)):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return "sha256:" + digest.hexdigest()


def dependency_lock_digest(root: Path) -> str:
    """The digest of the dependency lock file, empty when there is none."""
    lock = root / LOCK_FILE
    if not lock.is_file():
        return ""
    return _digest_bytes(lock.read_bytes())


def harness_revision(root: Path) -> str:
    """The git revision, or a content digest when git cannot answer."""
    try:
        result = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                                capture_output=True, timeout=10)
        if result.returncode == 0:
            return result.stdout.decode("utf-8").strip()
    except Exception:  # noqa: BLE001 - no git is not a failure
        pass
    return source_digest(root)


def provenance(root: Path) -> dict[str, str]:
    """Everything the manifest needs about the environment."""
    import platform
    return {
        "harness_commit": harness_revision(root),
        "dependency_lock_sha256": dependency_lock_digest(root),
        "python_version": platform.python_version(),
        "source_digest": source_digest(root),
    }
