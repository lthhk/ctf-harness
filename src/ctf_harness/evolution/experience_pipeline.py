"""Experience pipeline: propose -> consolidate -> promote -> inject -> feedback.

The pipeline keeps one canonical candidate pool and one canonical set of
Markdown experience files.  Every mutation is idempotent and runs under a file
lock, because real runs finish in background threads and may be reflected from
more than one process.

Trust levels still matter:
* a single run proposes a candidate;
* independent ``challenge_id`` values give it support;
* consolidation merges wordings that say the same thing;
* promotion writes only statements that pass the scope gates, have enough
  independent support and meet the confidence threshold.

The platform-specific identifiers stay in the candidate pool as provenance and
never enter the reusable Markdown knowledge files.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from ..config import Settings
from .lesson import (
    Lesson,
    LessonType,
    ScopeVerdict,
    content_terms,
    knowledge_dir_for,
    lesson_id_for,
    normalize_key,
    scene_vocabulary,
)
from .reflector import Consolidator, Reflector
from .trajectory import Trajectory, extract_trajectory


CANDIDATE_RELPATH = Path("experience_candidates") / "lessons.jsonl"
PROCESSED_RELPATH = Path("experience_candidates") / "processed_runs.json"
SIMILARITY_MERGE = 0.55
DEFAULT_MIN_SUPPORT = 2
DEFAULT_MIN_CONFIDENCE = 0.6
# A promoted lesson already carries multi-challenge support.  Feedback samples
# adjust its confidence smoothly instead of letting one run dominate it.
FEEDBACK_PRIOR_STRENGTH = 8.0

_RANDOM_TASK_ID = re.compile(r"^T-[0-9a-f]{8,}$", re.IGNORECASE)

# The first reflector fallback generated a "verification" lesson for every
# delivered candidate without checking whether a rejection or a target-byte
# mismatch had actually happened.  Older pools may still contain that exact
# mechanically generated statement.  It is identified by the statement and the
# absence of any supporting evidence, never by a challenge or run id.
_UNSOUND_LEGACY_FALLBACKS: tuple[tuple[str, str], ...] = (
    (
        "准备提交的候选串，和目标自己返回的响应正文",
        "候选串必须与目标返回内容逐字一致",
    ),
)

_LESSON_FILE_TEMPLATE = """---
source: "自动经验沉淀"
version: "{version}"
category: {category}
scene: {scene}
generated_by: "ctf-harness experience promote"
---

# 场景经验：{scene}

自动沉淀的场景级经验。每条经验都有一个**可观察的线索**和一个**可执行的下一步**；
这里不记录任何一道题的题号、地址或答案，只保留换一道题仍然成立的部分。

检索词：{keywords}

{blocks}
"""

_TYPE_LABEL = {
    LessonType.technique.value: "手法",
    LessonType.pitfall.value: "坑",
    LessonType.verification.value: "验证",
    LessonType.workflow.value: "工作流",
}

_GENERIC_TERMS = {
    "经验", "线索", "下一步", "工作流", "手法", "验证", "坑", "目标", "响应",
    "请求", "页面", "内容", "状态码", "可以用", "使用", "之后", "然后", "一个",
    "观察", "确认", "直接", "返回", "结果", "出现", "存在", "尝试", "继续",
}

# Technical anchors used only for cross-type equivalence.  A lesson written as
# ``technique`` and another written as ``workflow`` can describe the very same
# reusable fact; generic instruction words must not make them look equivalent.
_TECH_STOPWORDS = {
    "web", "request", "response", "http", "https", "target", "page", "result",
    "use", "using", "used", "check", "confirm", "get", "post", "put", "delete",
    "patch", "head", "options", "status", "endpoint", "parameter", "parameters",
    "payload", "tool", "tools", "file", "files", "value", "values", "data",
    "info", "after", "before", "when", "then", "one", "only", "input", "output",
    "form", "field", "fields", "error", "errors", "html", "body", "method",
    "url", "return", "returns", "need", "should", "must", "can", "first", "next",
    "step", "search", "query", "content", "schema", "api", "json", "text",
    "page", "endpoint", "requestbody", "operationid", "read", "write", "follow",
    "same", "different", "possible", "current", "server", "response",
}
_TECH_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{2,}")
_TECH_PATH_RE = re.compile(r"/[A-Za-z0-9_.{}?=&%/-]{2,}")


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _esc(value: str) -> str:
    """A line value inside the generated Markdown file."""
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _technical_terms(text: str) -> set[str]:
    """Concrete technical anchors (tokens, paths), without generic verbs."""
    lowered = (text or "").lower()
    words = {
        word.rstrip(".,;:") for word in _TECH_WORD_RE.findall(lowered)
        if word not in _TECH_STOPWORDS and len(word) >= 3
    }
    paths = {path.rstrip(".,;:") for path in _TECH_PATH_RE.findall(lowered)
             if len(path) >= 3}
    return {item for item in words | paths if item}


def _overlap(a: set[str], b: set[str]) -> tuple[int, float]:
    if not a or not b:
        return 0, 0.0
    shared = len(a & b)
    return shared, shared / max(1, min(len(a), len(b)))


def _same_experience(a: Lesson, b: Lesson, *,
                     similarity_threshold: float = SIMILARITY_MERGE) -> bool:
    """Whether two lessons state the same reusable fact.

    Same-type lessons use content-word Jaccard similarity.  Cross-type lessons
    require a strong shared observable cue *and* a shared action anchor, so a
    technique lesson and a workflow lesson about the same fact can be collapsed
    without merging two different SQLi techniques that merely both say SQL.
    """
    if a.scene != b.scene:
        return False
    if a.lesson_id and b.lesson_id and a.lesson_id == b.lesson_id:
        return True
    if normalize_key(a.scene, a.lesson_type.value, f"{a.cue} {a.lesson}") == normalize_key(
            b.scene, b.lesson_type.value, f"{b.cue} {b.lesson}"):
        return True
    if a.lesson_type is b.lesson_type and a.similarity(b) >= similarity_threshold:
        return True
    if a.lesson_type is b.lesson_type:
        return False
    cue_shared, cue_ratio = _overlap(_technical_terms(a.cue), _technical_terms(b.cue))
    action_shared, action_ratio = _overlap(
        _technical_terms(f"{a.next_step} {a.lesson}"),
        _technical_terms(f"{b.next_step} {b.lesson}"),
    )
    return cue_shared >= 2 and cue_ratio >= 0.35 and action_shared >= 1 and action_ratio >= 0.2


class _ThreadLocks:
    def __init__(self) -> None:
        self.guard = threading.Lock()
        self.locks: dict[str, threading.RLock] = {}

    def for_path(self, path: Path) -> threading.RLock:
        key = str(path.resolve())
        with self.guard:
            return self.locks.setdefault(key, threading.RLock())


_THREAD_LOCKS = _ThreadLocks()


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """Cross-thread + cross-process lock for the candidate pool."""
    path.parent.mkdir(parents=True, exist_ok=True)
    thread_lock = _THREAD_LOCKS.for_path(path)
    with thread_lock:
        handle = path.open("a+", encoding="utf-8")
        try:
            try:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            except (ImportError, OSError):
                pass
            yield
        finally:
            try:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except (ImportError, OSError):
                pass
            handle.close()


def _union_list(*values: Any) -> list[str]:
    out: set[str] = set()
    for value in values:
        if isinstance(value, str):
            values_iter = [value]
        elif value:
            values_iter = value
        else:
            continue
        for item in values_iter:
            text = str(item or "").strip()
            if text:
                out.add(text)
    return sorted(out)


def _normalize_record(record: dict[str, Any]) -> dict[str, Any]:
    """Fill the canonical fields every record is expected to carry."""
    data = dict(record)
    lesson = Lesson.from_dict(data)
    canonical = lesson.to_dict()
    # JSONL metadata that is not part of a Lesson itself.
    for key in (
        "key", "created_at", "updated_at", "promoted", "promoted_at", "consolidated",
        "members", "consolidated_into", "merged_into", "merged_from",
        "base_confidence", "usage_count",
        "success_count", "failure_count", "last_used_at", "last_outcome",
        "review_status", "used_runs", "feedback_runs",
    ):
        if key in data:
            canonical[key] = data[key]
    canonical["scene"] = lesson.scene
    canonical["type"] = lesson.lesson_type.value
    canonical["cue"] = lesson.cue
    canonical["lesson"] = lesson.lesson
    canonical["next_step"] = lesson.next_step
    canonical["origin"] = lesson.origin
    canonical["confidence"] = lesson.confidence
    canonical["evidence"] = list(lesson.evidence)
    canonical["runs"] = list(lesson.runs)
    canonical["tasks"] = list(lesson.tasks)
    canonical["challenges"] = list(lesson.challenges)
    canonical["status"] = lesson.status
    canonical["lesson_version"] = lesson.lesson_version
    canonical["lesson_id"] = lesson.lesson_id or lesson_id_for(lesson)
    canonical["key"] = normalize_key(lesson.scene, lesson.lesson_type.value,
                                     f"{lesson.cue} {lesson.lesson}")
    canonical.setdefault("created_at", _now())
    canonical.setdefault("updated_at", canonical["created_at"])
    canonical.setdefault("promoted", False)
    canonical["consolidated"] = bool(canonical.get("consolidated"))
    canonical["members"] = _union_list(canonical.get("members"))
    canonical["merged_from"] = _union_list(canonical.get("merged_from"))
    canonical["used_runs"] = _union_list(canonical.get("used_runs"))
    canonical["feedback_runs"] = _union_list(canonical.get("feedback_runs"))
    canonical["base_confidence"] = max(
        0.0, min(1.0, _as_float(canonical.get("base_confidence"), lesson.confidence))
    )
    canonical["usage_count"] = max(0, _as_int(canonical.get("usage_count"), 0))
    canonical["success_count"] = max(0, _as_int(canonical.get("success_count"), 0))
    canonical["failure_count"] = max(0, _as_int(canonical.get("failure_count"), 0))
    canonical["review_status"] = str(canonical.get("review_status") or "active")
    canonical["status"] = canonical["status"] if canonical["status"] in (
        "active", "superseded", "retired"
    ) else "active"
    return canonical


def _merge_metadata(target: dict[str, Any], source: dict[str, Any]) -> bool:
    """Merge provenance and feedback counters; return True when something changed."""
    changed = False
    for field in ("runs", "tasks", "challenges", "evidence", "merged_from",
                  "used_runs", "feedback_runs"):
        before = list(target.get(field) or [])
        after = _union_list(before, source.get(field))
        if after != before:
            target[field] = after
            changed = True
    for field in ("usage_count", "success_count", "failure_count"):
        before = _as_int(target.get(field), 0)
        after = max(before, _as_int(source.get(field), 0))
        if after != before:
            target[field] = after
            changed = True
    source_members = _union_list(source.get("members"))
    real_source_consolidation = bool(
        source.get("consolidated") and len(source_members) >= 2)
    target_members = _union_list(target.get("members"))
    if real_source_consolidation or (target.get("consolidated") and len(target_members) >= 2):
        after = _union_list(target_members, source_members)
        if after != target_members:
            target["members"] = after
            changed = True
        if real_source_consolidation and not target.get("consolidated"):
            target["consolidated"] = True
            changed = True
    if str(target.get("origin")) != "success" and str(source.get("origin")) == "success":
        target["origin"] = "success"
        changed = True
    target_conf = _as_float(target.get("confidence"), 0.0)
    source_conf = _as_float(source.get("confidence"), 0.0)
    if source_conf > target_conf:
        target["confidence"] = source_conf
        changed = True
    return changed


def _dedupe_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse exact duplicate IDs and normalized keys, preserving provenance."""
    normalized = [_normalize_record(record) for record in records if isinstance(record, dict)]
    out: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    by_key: dict[str, dict[str, Any]] = {}

    def score(record: dict[str, Any]) -> tuple[int, int, int]:
        return (
            1 if record.get("consolidated") and len(record.get("members") or []) >= 2 else 0,
            len(record.get("challenges") or record.get("runs") or []),
            len(record.get("runs") or []),
        )

    # First keep the best record per stable lesson_id.
    for record in normalized:
        lesson_id = str(record.get("lesson_id") or "")
        existing = by_id.get(lesson_id)
        if existing is None:
            by_id[lesson_id] = record
            continue
        if score(record) > score(existing):
            _merge_metadata(record, existing)
            by_id[lesson_id] = record
        else:
            _merge_metadata(existing, record)

    # Then collapse records whose canonical term key is identical.
    for record in by_id.values():
        key = normalize_key(str(record.get("scene") or "workflow"),
                           str(record.get("type") or "technique"),
                           f"{record.get('cue', '')} {record.get('lesson', '')}")
        record["key"] = str(record.get("key") or key)
        existing = by_key.get(key)
        if existing is None:
            by_key[key] = record
            out.append(record)
            continue
        if score(record) > score(existing):
            _merge_metadata(record, existing)
            position = out.index(existing)
            out[position] = record
            by_key[key] = record
        else:
            _merge_metadata(existing, record)
    return out


class ExperiencePipeline:
    """The automatic experience loop."""

    def __init__(self, settings: Settings | None = None, store: Any = None,
                 gateway: Any = None):
        self.settings = settings or Settings.load()
        self._store = store
        self.gateway = gateway
        self._skills: list[Any] | None = None

    # --- paths ---
    @property
    def candidate_path(self) -> Path:
        return self.settings.indexes_root / CANDIDATE_RELPATH

    @property
    def processed_path(self) -> Path:
        return self.settings.indexes_root / PROCESSED_RELPATH

    @property
    def pool_lock_path(self) -> Path:
        return self.settings.indexes_root / "experience_candidates" / ".pool.lock"

    def run_lock_path(self, run_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", run_id or "run")
        return self.settings.indexes_root / "experience_candidates" / "locks" / f"{safe}.lock"

    def knowledge_dir(self, scene: str) -> Path:
        return self.settings.project_root / "knowledge" / knowledge_dir_for(scene)

    def lesson_file(self, scene: str) -> Path:
        return self.knowledge_dir(scene) / f"lessons-{scene}.md"

    # --- the store ---
    def store(self) -> Any:
        if self._store is None:
            self._store = self.settings.open_store(test=False)
        return self._store

    def close(self) -> None:
        if self._store is not None:
            try:
                self._store.close()
            except Exception:  # noqa: BLE001 - closing must never raise
                pass
            self._store = None

    # --- skills / scenes ---
    def skills(self) -> list[Any]:
        if self._skills is None:
            from ..skills.loader import SkillLoader
            self._skills = SkillLoader(self.settings.skill_registry_root).load_all()
        return self._skills

    def scenes(self) -> list[str]:
        return scene_vocabulary([skill.name for skill in self.skills()])

    # --- candidate pool ---
    def load_candidates(self) -> list[dict[str, Any]]:
        path = self.candidate_path
        if not path.exists():
            return []
        out: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                out.append(record)
        return out

    def save_candidates(self, records: list[dict[str, Any]]) -> None:
        path = self.candidate_path
        path.parent.mkdir(parents=True, exist_ok=True)
        deduped = _dedupe_records(records)
        tmp = path.with_suffix(".jsonl.tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            for record in deduped:
                handle.write(json.dumps(_clean(record), ensure_ascii=False) + "\n")
        tmp.replace(path)

    def _load_processed(self) -> dict[str, Any]:
        path = self.processed_path
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save_processed(self, data: dict[str, Any]) -> None:
        path = self.processed_path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n",
                       encoding="utf-8")
        tmp.replace(path)

    def run_fingerprint(self, run_id: str, verdict: str | None = None) -> str:
        try:
            snapshot = self.store().snapshot(run_id) or {}
        except Exception:  # noqa: BLE001 - a missing run falls back to its id
            snapshot = {}
        try:
            usage = self.store().usage_summary(run_id) or {}
        except Exception:  # noqa: BLE001
            usage = {}
        payload = {
            "run_id": run_id,
            "task_id": snapshot.get("task_id"),
            "challenge_id": snapshot.get("challenge_id"),
            "status": snapshot.get("status"),
            "verification": snapshot.get("verification_status"),
            "stop_code": snapshot.get("stop_code"),
            "last_seq": snapshot.get("last_seq"),
            "verdict": verdict,
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "requests": usage.get("requests"),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
                                         default=str).encode("utf-8")).hexdigest()

    # --- step 1: propose ---
    def propose(self, run_id: str, verdict: str | None = None,
                *, force: bool = False) -> list[dict[str, Any]]:
        """Extract the lessons of one run and merge them into the pool.

        The processed-run fingerprint makes reflection idempotent: the same
        terminal run is not sent to the reflection model again unless its
        state changed or the caller explicitly passes ``force=True``.
        """
        with _file_lock(self.run_lock_path(run_id)):
            fingerprint = self.run_fingerprint(run_id, verdict)
            processed = self._load_processed()
            previous = processed.get(run_id) if isinstance(processed.get(run_id), dict) else {}
            if not force and previous.get("fingerprint") == fingerprint:
                return []

            should_archive = True
            try:
                record = self._record_for_gate(run_id)
                if record is not None:
                    if record.get("execution_origin") != "real_model":
                        should_archive = False
                    if record.get("interaction") != "autonomous":
                        should_archive = False
            except Exception:  # noqa: BLE001 - archive gate is separate from reflection
                should_archive = True
            if should_archive:
                self._archive(run_id)

            traj = self.trajectory(run_id, verdict=verdict)
            # The harness itself must never turn a Mock or assisted transcript
            # into reusable knowledge.  The archive gate performs the same
            # check, but reflection can also be called directly in tests and
            # tools, so keep this guard local as well.
            if not force and self._is_non_learning_run(run_id):
                self._mark_processed(run_id, fingerprint, verdict, 0)
                return []
            reflector = Reflector(self.gateway, scenes=self.scenes())
            lessons = reflector.reflect(traj)
            accepted: list[Lesson] = []
            if lessons:
                with _file_lock(self.pool_lock_path):
                    records = self.load_candidates()
                    for lesson in lessons:
                        if self._merge(records, lesson, traj) is None:
                            continue
                        accepted.append(lesson)
                    if accepted:
                        self.save_candidates([_clean(record) for record in records])
            self._mark_processed(run_id, fingerprint, verdict, len(accepted))
            return accepted

    def _record_for_gate(self, run_id: str) -> dict[str, Any] | None:
        try:
            snap = self.store().snapshot(run_id) or {}
        except Exception:  # noqa: BLE001
            return None
        if snap.get("execution_origin") is None and snap.get("interaction") is None:
            return None
        return snap

    def _is_non_learning_run(self, run_id: str) -> bool:
        record = self._record_for_gate(run_id)
        if record is None:
            return False
        if record.get("execution_origin") and record.get("execution_origin") != "real_model":
            return True
        if record.get("interaction") and record.get("interaction") != "autonomous":
            return True
        return False

    def _mark_processed(self, run_id: str, fingerprint: str, verdict: str | None,
                        lesson_count: int) -> None:
        with _file_lock(self.pool_lock_path):
            processed = self._load_processed()
            processed[run_id] = {
                "fingerprint": fingerprint,
                "processed_at": _now(),
                "verdict": verdict,
                "lessons": lesson_count,
            }
            self._save_processed(processed)

    def _archive(self, run_id: str) -> None:
        """Write the run's archive record next to the lessons it produced."""
        from .experience_archive import archive_run

        try:
            archive_run(self.store(), run_id, self.settings.indexes_root / "experience_corpus")
        except Exception:  # noqa: BLE001 - the archive is a side copy, never a blocker
            return

    def trajectory(self, run_id: str, verdict: str | None = None) -> Trajectory:
        """The facts of one run, read back from what was stored."""
        run_dir = self.settings.runs_root / run_id
        return extract_trajectory(
            self.store(), run_id,
            attempts_dir=run_dir / "attempts",
            state_path=run_dir / "state.json",
            verdict=verdict,
            skills=self.skills(),
        )

    def _merge(self, records: list[dict[str, Any]], lesson: Lesson,
               traj: Trajectory) -> dict[str, Any] | None:
        """One lesson into the pool: duplicate statements merge, never duplicate."""
        record_new = _normalize_record(lesson.to_dict())
        record_new["key"] = normalize_key(lesson.scene, lesson.lesson_type.value,
                                          f"{lesson.cue} {lesson.lesson}")
        record_new["created_at"] = _now()
        record_new["updated_at"] = record_new["created_at"]
        record_new["promoted"] = False
        record_new["consolidated"] = False
        record_new["status"] = "active"
        record_new["review_status"] = "active"
        record_new["base_confidence"] = lesson.confidence

        candidates: list[dict[str, Any]] = []
        blocked = False
        for index, raw in enumerate(records):
            record = _normalize_record(raw)
            records[index] = record
            other = Lesson.from_dict(record)
            if not _same_experience(other, lesson):
                continue
            if (record.get("status") != "active"
                    or str(record.get("review_status") or "active") == "pending_review"
                    or record.get("consolidated_into")
                    or record.get("merged_into")):
                blocked = True
                continue
            candidates.append(record)
        if not candidates:
            if blocked:
                # A quarantined or already-merged statement must not be
                # resurrected by appending a fresh active duplicate.
                return None
            records.append(record_new)
            return record_new

        target = max(candidates, key=lambda item: (
            1 if item.get("consolidated") else 0,
            len(item.get("challenges") or item.get("runs") or []),
        ))
        old_conf = _as_float(target.get("confidence"), lesson.confidence)
        old_base = _as_float(target.get("base_confidence"), old_conf)
        before_support = self._support(target)
        _merge_metadata(target, record_new)
        after_support = self._support(target)
        added_support = max(0, after_support - before_support)
        if added_support:
            old_weight = max(1, before_support)
            target["confidence"] = round(
                (old_conf * old_weight + lesson.confidence * added_support)
                / (old_weight + added_support), 4)
            target["base_confidence"] = round(
                (old_base * old_weight + lesson.confidence * added_support)
                / (old_weight + added_support), 4)
        else:
            # Re-running the same challenge does not add independent support,
            # so it must not inflate the confidence of an existing lesson.
            target["confidence"] = old_conf
            target["base_confidence"] = old_base
        if added_support:
            target["updated_at"] = _now()
        return target

    # --- step 2: consolidate ---
    def consolidate(self, gateway: Any = None, min_members: int = 2) -> list[dict[str, Any]]:
        """Merge candidates in the same scene/type that say the same thing."""
        gateway = gateway or self.gateway
        min_members = max(2, int(min_members or 2))
        consolidator = Consolidator(gateway)

        with _file_lock(self.pool_lock_path):
            records = _dedupe_records(self.load_candidates())
            eligible: list[dict[str, Any]] = []
            for record in records:
                if record.get("status") != "active":
                    continue
                if str(record.get("review_status") or "active") == "pending_review":
                    continue
                if record.get("consolidated") or record.get("consolidated_into"):
                    continue
                if record.get("merged_into"):
                    continue
                if Lesson.from_dict(record).scope()[0] is not ScopeVerdict.ok:
                    continue
                eligible.append(record)

        groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for record in eligible:
            key = (str(record.get("scene") or "workflow"),
                   str(record.get("type") or "technique"))
            groups.setdefault(key, []).append(record)

        proposals: list[tuple[dict[str, Any], Any]] = []
        for (scene, lesson_type), members in sorted(groups.items()):
            if len(members) < min_members:
                continue
            lessons = [Lesson.from_dict(record) for record in members]
            clusters = consolidator.consolidate(scene, lesson_type, lessons,
                                                 min_members=min_members)
            for cluster in clusters:
                proposals.append((cluster, members))

        if not proposals:
            return []

        out: list[dict[str, Any]] = []
        with _file_lock(self.pool_lock_path):
            records = _dedupe_records(self.load_candidates())
            by_id = {str(r.get("lesson_id")): r for r in records}
            for cluster, original_members in proposals:
                picked: list[dict[str, Any]] = []
                for index in cluster["members"]:
                    if not (0 <= index < len(original_members)):
                        continue
                    member_id = str(original_members[index].get("lesson_id") or "")
                    current = by_id.get(member_id)
                    if (current is None or current.get("status") != "active"
                            or current.get("consolidated")
                            or current.get("consolidated_into")):
                        continue
                    if current not in picked:
                        picked.append(current)
                if len(picked) < min_members:
                    continue
                merged = self._merged_record(
                    str(picked[0].get("scene") or "workflow"),
                    str(picked[0].get("type") or "technique"),
                    cluster, picked,
                )
                if merged is None:
                    continue
                merged_lesson = Lesson.from_dict(merged)
                existing = next(
                    (record for record in records
                     if record.get("status") == "active"
                     and record.get("consolidated")
                     and _same_experience(Lesson.from_dict(record), merged_lesson)),
                    None,
                )
                if existing is not None:
                    _merge_metadata(existing, merged)
                    merged = existing
                else:
                    records.append(merged)
                    by_id[merged["lesson_id"]] = merged
                for member in picked:
                    if member.get("consolidated_into") != merged["lesson_id"]:
                        member["consolidated_into"] = merged["lesson_id"]
                        member["updated_at"] = _now()
                out.append(merged)
            self.save_candidates([_clean(record) for record in records])
        return out

    @staticmethod
    def _merged_record(scene: str, lesson_type: str, cluster: dict[str, Any],
                       picked: list[dict[str, Any]]) -> dict[str, Any] | None:
        """One consolidated candidate, with the provenance of all its members."""
        runs: list[str] = []
        tasks: list[str] = []
        challenges: list[str] = []
        evidence: list[str] = []
        member_ids: list[str] = []
        confidences: list[tuple[float, int]] = []
        for member in picked:
            runs.extend(str(run) for run in (member.get("runs") or []))
            tasks.extend(str(task) for task in (member.get("tasks") or []))
            challenges.extend(str(ch) for ch in (member.get("challenges") or []))
            evidence.extend(str(ref) for ref in (member.get("evidence") or []))
            member_ids.append(str(member.get("lesson_id") or ""))
            weight = max(1, len(member.get("challenges") or member.get("runs") or []))
            confidences.append((_as_float(member.get("confidence"), 0.5), weight))
        cue = str(cluster.get("cue") or "").strip()
        lesson_text = str(cluster.get("lesson") or "").strip()
        next_step = str(cluster.get("next_step") or "").strip()
        if not (cue and lesson_text and next_step):
            return None
        candidate_conf = _as_float(cluster.get("confidence"), 0.0)
        if candidate_conf <= 0.0:
            total = sum(weight for _conf, weight in confidences) or len(confidences) or 1
            candidate_conf = sum(conf * weight for conf, weight in confidences) / total
        candidate_conf = max(0.0, min(1.0, candidate_conf))
        lesson = Lesson(
            scene=scene,
            lesson_type=LessonType(lesson_type),
            cue=cue,
            lesson=lesson_text,
            next_step=next_step,
            origin="success" if any(str(m.get("origin")) == "success" for m in picked) else "failure",
            confidence=candidate_conf,
            evidence=_union_list(evidence),
            runs=_union_list(runs),
            tasks=_union_list(tasks),
            challenges=_union_list(challenges),
        )
        record = _normalize_record(lesson.to_dict())
        record["key"] = normalize_key(scene, lesson_type, f"{cue} {lesson_text}")
        record["created_at"] = _now()
        record["updated_at"] = record["created_at"]
        record["promoted"] = False
        record["consolidated"] = True
        record["members"] = _union_list(member_ids)
        record["base_confidence"] = candidate_conf
        return record

    # --- step 3: promote ---
    def promote(self, min_support: int = DEFAULT_MIN_SUPPORT,
                min_confidence: float = DEFAULT_MIN_CONFIDENCE,
                dry_run: bool = False) -> list[dict[str, Any]]:
        """Write all supported, active candidates into the knowledge base."""
        with _file_lock(self.pool_lock_path):
            records = _dedupe_records(self.load_candidates())
            if not records and not self.candidate_path.exists():
                # A separate home/index root carries no information about the
                # knowledge tree and must not erase lesson files that belong to
                # the project.  An existing-but-empty pool is different: every
                # candidate was removed (for example by cleanup), so the derived
                # lesson files have to be removed as well.
                return []
            # Valid consolidated records replace their raw members.
            covered = {
                str(member)
                for record in records
                if record.get("status") == "active" and record.get("consolidated")
                and len(record.get("members") or []) >= 2
                for member in (record.get("members") or [])
                if member
            }
            active: list[dict[str, Any]] = []
            for record in records:
                if record.get("status") != "active":
                    continue
                if str(record.get("lesson_id")) in covered and not record.get("consolidated"):
                    continue
                if record.get("consolidated_into"):
                    continue
                if record.get("merged_into"):
                    continue
                if str(record.get("review_status") or "active") == "pending_review":
                    continue
                if Lesson.from_dict(record).scope()[0] is not ScopeVerdict.ok:
                    continue
                active.append(record)

            active.sort(key=self._canonical_score, reverse=True)
            groups: list[list[dict[str, Any]]] = []
            for record in active:
                lesson = Lesson.from_dict(record)
                target = None
                for group in groups:
                    if _same_experience(Lesson.from_dict(group[0]), lesson):
                        target = group
                        break
                if target is None:
                    groups.append([record])
                else:
                    target.append(record)

            promoted: list[dict[str, Any]] = []
            eligible_by_scene: dict[str, list[dict[str, Any]]] = {}
            canonical_ids: set[str] = set()
            for group in groups:
                canonical = group[0]
                duplicate_ids = [str(r.get("lesson_id")) for r in group[1:]]
                aggregated = dict(canonical)
                supporting = [canonical, *group[1:]]
                for other in group[1:]:
                    _merge_metadata(aggregated, other)
                    aggregated["members"] = _union_list(
                        aggregated.get("members"),
                        other.get("members"),
                        [other.get("lesson_id")] if other.get("lesson_id") else [],
                    )
                    if other.get("lesson_id"):
                        aggregated["merged_from"] = _union_list(
                            aggregated.get("merged_from"), [other.get("lesson_id")])
                support = self._support(aggregated)
                if group[1:]:
                    # Average confidence over the records weighted by their
                    # independent support, not merely the maximum.
                    weights = [max(1, self._support(record)) for record in supporting]
                    aggregated["confidence"] = round(sum(
                        _as_float(record.get("confidence"), 0.5) * weight
                        for record, weight in zip(supporting, weights)
                    ) / max(1, sum(weights)), 4)
                if support < max(1, int(min_support)):
                    continue
                if _as_float(aggregated.get("confidence"), 0.0) < float(min_confidence):
                    continue
                canonical.update(aggregated)
                canonical["promoted"] = True
                canonical["promoted_at"] = canonical.get("promoted_at") or _now()
                canonical["updated_at"] = _now()
                canonical_ids.add(str(canonical.get("lesson_id")))
                promoted.append(canonical)
                eligible_by_scene.setdefault(str(canonical.get("scene") or "workflow"),
                                             []).append(canonical)
                for other in group[1:]:
                    if other.get("lesson_id"):
                        other["merged_into"] = canonical.get("lesson_id")
                    other["promoted"] = False

            for record in records:
                if str(record.get("lesson_id")) not in canonical_ids:
                    record["promoted"] = False

            if dry_run:
                return promoted

            # The Markdown files are a derived view: rebuild each scene from
            # the current canonical set and remove files with no active rows.
            existing_files = {
                path.stem.replace("lessons-", ""): path
                for path in (self.settings.project_root / "knowledge").glob("*/lessons-*.md")
            }
            for scene in sorted(set(existing_files) | set(eligible_by_scene)):
                rows = eligible_by_scene.get(scene, [])
                path = existing_files.get(scene) or self.lesson_file(scene)
                if not rows:
                    if path.exists():
                        path.unlink()
                    continue
                self._write_lessons(scene, rows)
            self.save_candidates([_clean(record) for record in records])
        return promoted

    def _canonical_score(self, record: dict[str, Any]) -> tuple[int, int, float, int]:
        return (
            1 if record.get("consolidated") and len(record.get("members") or []) >= 2 else 0,
            self._support(record),
            _as_float(record.get("confidence"), 0.0),
            1 if record.get("status") == "active" else 0,
        )

    @staticmethod
    def _support(record: dict[str, Any]) -> int:
        """How many independent challenges support this candidate.

        ``task_id`` is assigned per registration and is not a difficulty
        identity: two registrations of the same challenge must not count as two
        independent episodes.  ``challenge_id`` is the stable unit.
        """
        challenges = {str(ch).strip() for ch in (record.get("challenges") or []) if str(ch).strip()}
        if challenges:
            return len(challenges)
        # Legacy records (before challenge_id was recorded) often only have
        # task ids.  Keep genuine catalog ids, ignore generated T-<hex> ids.
        stable_tasks = {
            str(task).strip() for task in (record.get("tasks") or [])
            if str(task).strip() and not _RANDOM_TASK_ID.match(str(task).strip())
        }
        if stable_tasks:
            return len(stable_tasks)
        # A bare run id is one episode, not proof of independent support.  A
        # legacy candidate whose challenge could not be recovered stays in the
        # pool but is not promoted on an assumed number of challenges.
        return 0

    def _write_lessons(self, scene: str, rows: list[dict[str, Any]]) -> Path:
        """(Re)write one scene's lesson file from canonical candidates."""
        path = self.lesson_file(scene)
        path.parent.mkdir(parents=True, exist_ok=True)
        ordered = sorted(rows, key=lambda item: (
            -self._support(item), str(item.get("type")), str(item.get("cue"))))
        blocks: list[str] = []
        all_terms: dict[str, int] = {}
        for record in ordered:
            cue = _esc(record.get("cue"))
            lesson_text = _esc(record.get("lesson"))
            next_step = _esc(record.get("next_step"))
            terms = _search_terms([{
                "cue": cue, "lesson": lesson_text, "next_step": next_step,
            }], limit=16)
            for term in terms.split():
                all_terms[term] = all_terms.get(term, 0) + 1
            lesson_id = _esc(record.get("lesson_id"))
            blocks.append(
                f"## {lesson_id}\n\n"
                f"- 线索（可观察）：{cue}\n"
                f"- 经验：{lesson_text}\n"
                f"- 下一步（可执行）：{next_step}\n"
                f"- 类型：{_TYPE_LABEL.get(str(record.get('type')), str(record.get('type')))}\n"
                f"- 支持：{self._support(record)} 个独立题目\n"
                f"- 置信度：{_as_float(record.get('confidence'), 0.0):.2f}\n"
                f"- 版本：v{_as_int(record.get('lesson_version'), 1)}\n"
                f"- 检索词：{terms}\n"
            )
        ranked_terms = sorted(all_terms.items(), key=lambda item: (-item[1], item[0]))[:24]
        keywords = " ".join(term for term, _cnt in ranked_terms) if ranked_terms else "经验 线索 下一步"
        body = self._render(scene, blocks, version=self._current_version(path),
                            keywords=keywords)
        current = path.read_text(encoding="utf-8") if path.exists() else ""
        if current == body:
            return path
        body = self._render(scene, blocks, version=self._next_version(path),
                            keywords=keywords)
        path.write_text(body, encoding="utf-8")
        return path

    @staticmethod
    def _render(scene: str, blocks: list[str], *, version: str, keywords: str) -> str:
        return _LESSON_FILE_TEMPLATE.format(
            version=version,
            category=knowledge_dir_for(scene),
            scene=scene,
            keywords=keywords,
            blocks="\n".join(blocks) if blocks else "（暂无）",
        )

    @staticmethod
    def _current_version(path: Path) -> str:
        if not path.exists():
            return "1.0"
        match = re.search(r'^version:\s*"([\d.]+)"', path.read_text(encoding="utf-8"), re.M)
        return match.group(1) if match else "1.0"

    @staticmethod
    def _rows_of(path: Path) -> list[dict[str, Any]]:
        """The experience rows a lesson file currently holds."""
        return _parse_lesson_table(path.read_text(encoding="utf-8"))

    @staticmethod
    def _next_version(path: Path) -> str:
        """The version of a regenerated file: one step above what is on disk."""
        if not path.exists():
            return "1.0"
        match = re.search(r'^version:\s*"([\d.]+)"', path.read_text(encoding="utf-8"), re.M)
        if not match:
            return "1.0"
        try:
            parts = [int(part) for part in match.group(1).split(".")]
        except ValueError:
            return "1.0"
        while len(parts) < 2:
            parts.append(0)
        parts[1] += 1
        return ".".join(str(part) for part in parts)

    # --- step 4: activate / maintain / audit ---
    def record_feedback(self, run_id: str, store: Any = None, *,
                        min_support: int = DEFAULT_MIN_SUPPORT,
                        min_confidence: float = DEFAULT_MIN_CONFIDENCE,
                        rebuild: bool = True) -> dict[str, Any]:
        """Record whether injected experiences were followed by solved runs.

        Feedback is per run, idempotent, and uses the real ``VERIFIED`` verdict.
        Repeated failures lower the effective confidence and mark an experience
        as ``pending_review`` so it stops being promoted or injected.  A later
        verified success can return it to active; the record is never deleted.
        """
        store = store or self.store()
        try:
            snapshot = store.snapshot(run_id) or {}
        except Exception:  # noqa: BLE001
            return {"run_id": run_id, "lessons": [], "skipped": True}
        verified = (str(snapshot.get("status") or "").upper() == "SUCCEEDED"
                    and str(snapshot.get("verification_status") or "").upper() == "VERIFIED")
        lesson_ids = self.injected_lesson_ids(store, run_id)
        if not lesson_ids:
            return {"run_id": run_id, "lessons": [], "verified": verified}
        updated: list[str] = []
        with _file_lock(self.pool_lock_path):
            records = _dedupe_records(self.load_candidates())
            by_id = {str(r.get("lesson_id")): r for r in records}
            for lesson_id in lesson_ids:
                record = by_id.get(lesson_id)
                if record is not None:
                    owner_id = str(record.get("consolidated_into") or "")
                    if owner_id and owner_id in by_id:
                        record = by_id[owner_id]
                if record is None:
                    for candidate in records:
                        if candidate.get("consolidated_into") == lesson_id:
                            record = by_id.get(str(candidate.get("consolidated_into")))
                            break
                if record is None:
                    continue
                if run_id in _union_list(record.get("feedback_runs")):
                    continue
                record["usage_count"] = _as_int(record.get("usage_count"), 0) + 1
                if verified:
                    record["success_count"] = _as_int(record.get("success_count"), 0) + 1
                else:
                    record["failure_count"] = _as_int(record.get("failure_count"), 0) + 1
                record["last_used_at"] = _now()
                record["last_outcome"] = "verified" if verified else "failed"
                record["used_runs"] = _union_list(record.get("used_runs"), [run_id])
                record["feedback_runs"] = _union_list(record.get("feedback_runs"), [run_id])
                successes = _as_int(record.get("success_count"), 0)
                failures = _as_int(record.get("failure_count"), 0)
                base = _as_float(record.get("base_confidence"), record.get("confidence", 0.5))
                if base <= 0:
                    base = _as_float(record.get("confidence"), 0.5)
                record["base_confidence"] = base
                # Beta-style smoothing around the promotion-time confidence:
                # no feedback keeps the base, successes raise it and failures
                # lower it without letting a single noisy run erase it.
                record["confidence"] = round(
                    max(0.05, min(1.0, (
                        base * FEEDBACK_PRIOR_STRENGTH + successes
                    ) / (
                        FEEDBACK_PRIOR_STRENGTH + successes + failures
                    ))), 4)
                if failures >= 2 and failures > successes:
                    record["review_status"] = "pending_review"
                elif successes > 0:
                    record["review_status"] = "active"
                record["updated_at"] = _now()
                updated.append(lesson_id)
            if updated:
                self.save_candidates([_clean(record) for record in records])
        if updated and rebuild:
            # The file's confidence/support lines are derived from the pool.
            self.promote(min_support=min_support, min_confidence=min_confidence,
                         dry_run=False)
        return {"run_id": run_id, "lessons": sorted(set(updated)), "verified": verified}

    @staticmethod
    def injected_lesson_ids(store: Any, run_id: str) -> list[str]:
        """The experience ids the agent actually received in one run."""
        from ..evaluation.records import all_events

        out: set[str] = set()
        try:
            events = all_events(store, run_id)
        except Exception:  # noqa: BLE001
            return []
        for event in events:
            kind = str(event.get("event_type") or "")
            data = event.get("data")
            if data is None:
                data = event.get("payload")
            if not isinstance(data, dict):
                continue
            if kind == "experience.injected" or (
                    kind == "knowledge.retrieved" and data.get("kind") == "experience"):
                for item in data.get("lesson_ids") or []:
                    value = str(item or "").strip()
                    if value:
                        out.add(value)
        return sorted(out)

    def effectiveness(self, store: Any = None) -> dict[str, Any]:
        """Compare verified success, steps and tokens for matched vs unmatched runs."""
        store = store or self.store()
        groups = {
            "matched": {"runs": 0, "verified": 0, "steps": 0, "tokens": 0},
            "unmatched": {"runs": 0, "verified": 0, "steps": 0, "tokens": 0},
        }
        terminal = {"SUCCEEDED", "EXHAUSTED", "FAILED", "STOPPED", "CANCELLED", "INTERRUPTED"}
        try:
            runs = store.list_runs(limit=100_000)
        except Exception:  # noqa: BLE001
            runs = []
        for run in runs:
            if str(run.get("status") or "") not in terminal:
                continue
            if str(run.get("execution_origin") or "real_model") != "real_model":
                continue
            if str(run.get("interaction") or "autonomous") != "autonomous":
                continue
            run_id = str(run.get("run_id") or "")
            if not run_id:
                continue
            matched = bool(self.injected_lesson_ids(store, run_id))
            bucket = groups["matched" if matched else "unmatched"]
            usage = run.get("usage")
            if isinstance(usage, str):
                try:
                    usage = json.loads(usage or "{}")
                except ValueError:
                    usage = {}
            if not isinstance(usage, dict):
                usage = {}
            bucket["runs"] += 1
            if (str(run.get("status") or "").upper() == "SUCCEEDED"
                    and str(run.get("verification_status") or "").upper() == "VERIFIED"):
                bucket["verified"] += 1
            bucket["steps"] += _as_int(usage.get("tool_calls_used"), 0)
            bucket["tokens"] += _as_int(usage.get("tokens_used"), 0)

        for key, bucket in groups.items():
            count = bucket["runs"]
            groups[key] = {
                "runs": count,
                "verified": bucket["verified"],
                "success_rate": round(bucket["verified"] / count, 4) if count else 0.0,
                "avg_steps": round(bucket["steps"] / count, 2) if count else 0.0,
                "avg_tokens": round(bucket["tokens"] / count, 2) if count else 0.0,
            }
        return groups

    def audit(self) -> dict[str, Any]:
        """Check the pool and the generated files for drift and pollution."""
        records = _dedupe_records(self.load_candidates())
        issues: list[dict[str, Any]] = []
        ids: dict[str, int] = {}
        keys: dict[str, int] = {}
        for record in records:
            lesson_id = str(record.get("lesson_id") or "")
            ids[lesson_id] = ids.get(lesson_id, 0) + 1
            key = normalize_key(str(record.get("scene") or "workflow"),
                               str(record.get("type") or "technique"),
                               f"{record.get('cue', '')} {record.get('lesson', '')}")
            keys[key] = keys.get(key, 0) + 1
            verdict, reason = Lesson.from_dict(record).scope()
            if verdict is not ScopeVerdict.ok:
                issues.append({"kind": "invalid_scope", "lesson_id": lesson_id,
                               "reason": reason})
            if record.get("consolidated") and len(record.get("members") or []) < 2:
                issues.append({"kind": "single_member_consolidated",
                               "lesson_id": lesson_id})
            if (record.get("runs") and not record.get("challenges")
                    and not any(not _RANDOM_TASK_ID.match(str(t)) for t in (record.get("tasks") or []))):
                issues.append({"kind": "missing_challenge_id", "lesson_id": lesson_id})
            if (record.get("promoted") and (record.get("status") != "active"
                                            or self._support(record) < DEFAULT_MIN_SUPPORT)):
                issues.append({"kind": "unsupported_promoted", "lesson_id": lesson_id})
        for lesson_id, count in ids.items():
            if count > 1:
                issues.append({"kind": "duplicate_lesson_id", "lesson_id": lesson_id,
                               "count": count})
        for key, count in keys.items():
            if count > 1:
                issues.append({"kind": "duplicate_key", "key": key, "count": count})

        active = [r for r in records if r.get("status") == "active"
                  and not r.get("consolidated_into") and not r.get("merged_into")]
        covered = {
            str(member)
            for record in active
            if record.get("consolidated") and len(record.get("members") or []) >= 2
            for member in (record.get("members") or [])
            if member
        }
        active = [r for r in active
                  if not (str(r.get("lesson_id")) in covered and not r.get("consolidated"))]
        for index, first in enumerate(active):
            first_lesson = Lesson.from_dict(first)
            for second in active[index + 1:]:
                if _same_experience(first_lesson, Lesson.from_dict(second)):
                    issues.append({
                        "kind": "semantic_duplicate",
                        "lesson_ids": [first.get("lesson_id"), second.get("lesson_id")],
                    })
        file_rows: dict[str, str] = {}
        for path in sorted((self.settings.project_root / "knowledge").glob("*/lessons-*.md")):
            scene = path.stem.replace("lessons-", "")
            for row in _parse_lesson_table(path.read_text(encoding="utf-8")):
                if row.get("lesson_id"):
                    file_rows[str(row["lesson_id"])] = scene
        active_ids = {str(r.get("lesson_id")) for r in active
                      if r.get("promoted") and r.get("status") == "active"}
        for lesson_id in sorted(active_ids - set(file_rows)):
            issues.append({"kind": "promoted_missing_from_file", "lesson_id": lesson_id})
        for lesson_id in sorted(set(file_rows) - active_ids):
            issues.append({"kind": "file_row_not_promoted", "lesson_id": lesson_id})
        return {
            "ok": not issues,
            "candidates": len(records),
            "active": len(active),
            "pending_review": sum(1 for r in records if r.get("review_status") == "pending_review"),
            "issues": issues,
        }

    def cleanup(self, *, min_support: int = DEFAULT_MIN_SUPPORT,
                min_confidence: float = DEFAULT_MIN_CONFIDENCE) -> dict[str, Any]:
        """Reconcile existing pollution: dedupe, backfill ids, drop noise, rebuild."""
        removed: list[dict[str, Any]] = []
        merged: list[dict[str, Any]] = []
        with _file_lock(self.pool_lock_path):
            records = [_normalize_record(r) for r in self.load_candidates()]

            # 1. Backfill the stable challenge id from the run store.
            for record in records:
                if record.get("challenges"):
                    continue
                for run_id in record.get("runs") or []:
                    try:
                        snapshot = self.store().snapshot(str(run_id)) or {}
                        challenge = str(snapshot.get("challenge_id") or "").strip()
                        if not challenge:
                            task_id = str(snapshot.get("task_id") or "")
                            reader = getattr(self.store(), "get_task", None)
                            if task_id and callable(reader):
                                challenge = str((reader(task_id) or {}).get("challenge_id") or "")
                        if challenge:
                            record["challenges"] = _union_list(record.get("challenges"), [challenge])
                    except Exception:  # noqa: BLE001 - old/deleted runs keep their existing id
                        continue

            # 2. Drop statements that fail the local scope gates.
            valid: list[dict[str, Any]] = []
            for record in records:
                if not record.get("evidence") and any(
                        record.get("cue", "").startswith(cue_prefix)
                        and lesson_prefix in record.get("lesson", "")
                        for cue_prefix, lesson_prefix in _UNSOUND_LEGACY_FALLBACKS):
                    removed.append({"lesson_id": record.get("lesson_id"),
                                    "reason": "unsound_legacy_fallback"})
                    continue
                verdict, reason = Lesson.from_dict(record).scope()
                if verdict is not ScopeVerdict.ok:
                    removed.append({"lesson_id": record.get("lesson_id"),
                                    "reason": f"invalid_scope: {reason}"})
                else:
                    valid.append(record)
            records = valid

            # 3. Remove single-member consolidated copies and fold their data
            #    back into the referenced raw candidate.
            by_id = {str(r.get("lesson_id")): r for r in records}
            single_members = [
                r for r in records
                if r.get("consolidated") and len(set(r.get("members") or [])) < 2
            ]
            for record in single_members:
                record_id = str(record.get("lesson_id") or "")
                members = _union_list(record.get("members"))
                other_members = [member_id for member_id in members
                                 if member_id != record_id]
                raw = by_id.get(other_members[0]) if len(other_members) == 1 else None
                if raw is not None and raw is not record:
                    _merge_metadata(raw, record)
                    if raw.get("consolidated_into") == record_id:
                        raw.pop("consolidated_into", None)
                    if not raw.get("consolidated") or len(raw.get("members") or []) < 2:
                        raw["consolidated"] = False
                        raw["members"] = []
                    for other in records:
                        if other.get("consolidated_into") == record_id:
                            other["consolidated_into"] = None
                    if record in records:
                        records.remove(record)
                    removed.append({"lesson_id": record_id,
                                    "reason": "single_member_consolidated"})
                else:
                    # A copy polluted with the consolidation flag but without
                    # a distinct member is the only surviving record.  Keep
                    # its content and demote it back to an ordinary candidate.
                    record["consolidated"] = False
                    record["members"] = []
                    record.pop("consolidated_into", None)
                    merged.append({"from": f"{record_id}#single-member",
                                   "into": record_id})

            records = _dedupe_records(records)
            # Older consolidations recorded the member ids on the canonical row
            # but never marked the raw rows, so promotion and audit treated the
            # same experience twice.  Re-link them now.
            for consolidated in records:
                if not (consolidated.get("consolidated")
                        and len(set(consolidated.get("members") or [])) >= 2):
                    continue
                owner_id = str(consolidated.get("lesson_id") or "")
                for member_id in consolidated.get("members") or []:
                    if not member_id or str(member_id) == owner_id:
                        continue
                    raw = next((r for r in records
                                if str(r.get("lesson_id")) == str(member_id)), None)
                    if raw is not None and raw is not consolidated:
                        raw["consolidated_into"] = owner_id

            # 4. Collapse semantic duplicates within a scene, including
            #    cross-type duplicates, keeping the strongest canonical row.
            active = sorted(
                [r for r in records if r.get("status") == "active"
                 and not r.get("consolidated_into") and not r.get("merged_into")],
                key=self._canonical_score, reverse=True,
            )
            absorbed: set[str] = set()
            id_alias: dict[str, str] = {}
            for index, canonical in enumerate(active):
                if str(canonical.get("lesson_id")) in absorbed:
                    continue
                canonical_lesson = Lesson.from_dict(canonical)
                for other in active[index + 1:]:
                    other_id = str(other.get("lesson_id"))
                    if other_id in absorbed or other.get("scene") != canonical.get("scene"):
                        continue
                    if not _same_experience(canonical_lesson, Lesson.from_dict(other)):
                        continue
                    _merge_metadata(canonical, other)
                    canonical["members"] = _union_list(
                        canonical.get("members"), other.get("members"), [other_id])
                    canonical["merged_from"] = _union_list(
                        canonical.get("merged_from"), [other_id])
                    absorbed.add(other_id)
                    id_alias[other_id] = str(canonical.get("lesson_id"))
                    merged.append({"from": other_id, "into": canonical.get("lesson_id")})
            if id_alias:
                for record in records:
                    target = record.get("consolidated_into")
                    if target in id_alias:
                        record["consolidated_into"] = id_alias[str(target)]
                    target = record.get("merged_into")
                    if target in id_alias:
                        record["merged_into"] = id_alias[str(target)]
                records = [r for r in records if str(r.get("lesson_id")) not in absorbed]

            records = _dedupe_records(records)
            known_ids = {str(r.get("lesson_id")) for r in records}
            for record in records:
                target = str(record.get("consolidated_into") or "")
                if target and target not in known_ids:
                    record["consolidated_into"] = None
            for record in records:
                record["promoted"] = False
            self.save_candidates([_clean(record) for record in records])

        promoted = self.promote(min_support=min_support, min_confidence=min_confidence)
        return {
            "removed": removed,
            "merged": merged,
            "remaining": len(records),
            "promoted": len(promoted),
        }

    # --- read back ---
    def lessons(self, scene: str | None = None, query: str | None = None) -> list[dict[str, Any]]:
        """The promoted lessons, read back out of the knowledge base."""
        rows: list[dict[str, Any]] = []
        for path in sorted((self.settings.project_root / "knowledge").glob("*/lessons-*.md")):
            file_scene = path.stem.replace("lessons-", "")
            if scene and file_scene != scene:
                continue
            for row in _parse_lesson_table(path.read_text(encoding="utf-8")):
                row["scene"] = file_scene
                row["file"] = str(path)
                rows.append(row)
        if query:
            needle = query.lower()
            rows = [row for row in rows if needle in json.dumps(row, ensure_ascii=False).lower()]
        return rows

    def status(self) -> dict[str, Any]:
        """What the pool and the knowledge base hold right now."""
        records = _dedupe_records(self.load_candidates())
        promoted = [record for record in records if record.get("promoted")]
        by_scene: dict[str, int] = {}
        by_status: dict[str, int] = {}
        for record in records:
            key = str(record.get("scene") or "workflow")
            by_scene[key] = by_scene.get(key, 0) + 1
            state = str(record.get("status") or "active")
            by_status[state] = by_status.get(state, 0) + 1
        processed = self._load_processed()
        return {
            "candidates": len(records),
            "promoted": len(promoted),
            "pending": len(records) - len(promoted),
            "consolidated": sum(1 for r in records if r.get("consolidated")),
            "pending_review": sum(1 for r in records if r.get("review_status") == "pending_review"),
            "by_scene": by_scene,
            "by_status": by_status,
            "processed_runs": len(processed),
            "candidate_file": str(self.candidate_path),
            "lesson_files": [str(path) for path in
                             sorted((self.settings.project_root / "knowledge").glob("*/lessons-*.md"))],
            "effectiveness": self.effectiveness(),
        }


def _clean(record: dict[str, Any]) -> dict[str, Any]:
    """The bookkeeping flags never reach the file."""
    return {key: value for key, value in record.items() if key != "merged"}


def _without_version(text: str) -> str:
    """The file without its version line, for comparing two renderings."""
    return re.sub(r'^version:\s*"[\d.]+"', 'version: ""', text or "", flags=re.M)


def _search_terms(rows: list[dict[str, str]], limit: int = 24) -> str:
    """Words a solver would think in, taken from the lessons themselves."""
    counts: dict[str, int] = {}
    for row in rows:
        for term in content_terms(f"{row.get('cue', '')} {row.get('lesson', '')} "
                                  f"{row.get('next_step', '')}"):
            if term in _GENERIC_TERMS or len(term) < 2:
                continue
            counts[term] = counts.get(term, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    terms = [term for term, _count in ranked[:limit]]
    return " ".join(terms) if terms else "经验 线索 下一步"


def _parse_lesson_table(text: str) -> list[dict[str, Any]]:
    """Parse both the current block format and the legacy Markdown table."""
    rows: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in text.splitlines():
        heading = re.match(r"^##\s+(L-[0-9a-fA-F]+)\s*$", line.strip())
        if heading:
            if current:
                rows.append(current)
            current = {"lesson_id": heading.group(1)}
            continue
        if current is not None:
            bullet = re.match(r"^\s*-\s*([^：:]+)[：:]\s*(.*)$", line)
            if not bullet:
                if line.strip().startswith("|"):
                    if current:
                        rows.append(current)
                    current = None
                continue
            key, value = bullet.group(1).strip(), bullet.group(2).strip()
            if key.startswith("线索"):
                current["cue"] = value
            elif key == "经验":
                current["lesson"] = value
            elif key.startswith("下一步"):
                current["next_step"] = value
            elif key == "类型":
                current["type_label"] = value
            elif key == "支持":
                current["support"] = value
            elif key == "置信度":
                current["confidence"] = value
            elif key == "版本":
                current["lesson_version"] = value.lstrip("v")
            elif key == "检索词":
                current["search_terms"] = value
    if current:
        rows.append(current)
    if rows:
        return rows

    # Legacy table rows (kept so old generated files can still be read).
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|") or line.startswith("| ---"):
            continue
        cells = [cell.strip().replace("\\|", "|") for cell in line.strip("|").split("|")]
        if len(cells) < 4 or cells[0] in ("线索（可观察）", ""):
            continue
        row: dict[str, Any] = {
            "cue": cells[0],
            "lesson": cells[1],
            "next_step": cells[2],
            "type_label": cells[3],
            "support": cells[4] if len(cells) > 4 else "",
        }
        if len(cells) > 5:
            row["lesson_id"] = cells[5]
        rows.append(row)
    return rows


# Kept as an alias because earlier callers/tests refer to the table parser.
_parse_lesson_rows = _parse_lesson_table


__all__ = [
    "ExperiencePipeline",
    "CANDIDATE_RELPATH",
    "DEFAULT_MIN_SUPPORT",
    "DEFAULT_MIN_CONFIDENCE",
    "_parse_lesson_table",
    "_parse_lesson_rows",
]
