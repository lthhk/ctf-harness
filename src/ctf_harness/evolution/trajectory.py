"""Trajectory: the facts of one finished run, read back from what was stored.

The reflection step must not re-read the model conversation and improvise: it
works on a summary of what the run actually did. This module builds that
summary from the persisted events and the persisted attempts, and nothing
else. A run that left no trace leaves no lesson.

Nothing here judges the run. The harness can see that a candidate was
delivered, that it was rejected, or that the budget ran out; whether the
candidate was *right* is the judge's business and is passed in from outside.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..models.skill import SkillManifest
from ..skills.router import SkillRouter


OUTCOME_VERIFIED = "verified"
OUTCOME_UNVERIFIED = "unverified"
OUTCOME_REJECTED = "rejected"
OUTCOME_EXHAUSTED = "exhausted"
OUTCOME_FAILED = "failed"
OUTCOME_STOPPED = "stopped"
OUTCOME_CANCELLED = "cancelled"
OUTCOME_INTERRUPTED = "interrupted"
OUTCOME_NO_DELIVERY = "no_delivery"

# Kept for callers written against the earlier vocabulary.  "delivered" no
# longer means success: a candidate that was never verified is unverified.
OUTCOME_DELIVERED = OUTCOME_UNVERIFIED
OUTCOME_ERROR = OUTCOME_FAILED


@dataclass
class Step:
    """One action of the run."""

    index: int
    tool: str
    arguments: dict[str, Any] = field(default_factory=dict)
    status: str = ""
    summary: str = ""
    signature: str = ""
    digest: str = ""
    artifact_refs: list[str] = field(default_factory=list)
    state: str = ""          # the progress verdict for this action
    repeat_count: int = 0


@dataclass
class Trajectory:
    """What one run did, in a form the reflector can reason about."""

    run_id: str
    task_id: str = ""
    challenge_id: str = ""
    model_id: str = ""
    status: str = ""
    stop_code: str | None = None
    outcome: str = OUTCOME_NO_DELIVERY
    verdict: str = ""              # the external judgement, when there is one
    verification: str = ""
    candidate_status: str = ""
    scenes: list[tuple[str, int]] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)
    repeats: list[dict[str, Any]] = field(default_factory=list)
    decisive: list[int] = field(default_factory=list)
    candidate: str = ""
    secrets: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=list)
    observations: list[str] = field(default_factory=list)
    rejection_reasons: list[str] = field(default_factory=list)
    tokens: int = 0
    model_requests: int = 0
    tool_calls: int = 0
    error: str = ""
    event_count: int = 0
    attempts_count: int = 0
    candidate_count: int = 0

    @property
    def origin(self) -> str:
        """Whether the stored verdict actually proved this run succeeded.

        A delivered candidate is a proposal, not a result.  The only success
        the harness may infer on its own is a ``SUCCEEDED`` run whose recorded
        verification is ``VERIFIED``.  An explicit external verdict can still
        override that, and every other terminal state is a failure story.
        """
        verdict = self.verdict.strip().lower()
        if verdict == "solved":
            return "success"
        if verdict in ("unsolved", "invalid_delivery"):
            return "failure"
        if (self.status.strip().upper() == "SUCCEEDED"
                and self.verification.strip().upper() == "VERIFIED"):
            return "success"
        return "failure"

    def scene_names(self, limit: int = 3) -> list[str]:
        return [name for name, _score in self.scenes[:limit]]

    def text(self) -> str:
        """The searchable text of the run: what was called and what came back."""
        parts: list[str] = []
        for step in self.steps:
            parts.append(step.tool)
            parts.append(json.dumps(step.arguments, ensure_ascii=False)[:400])
            parts.append(step.summary[:400])
        parts.extend(self.notes)
        parts.extend(self.facts)
        parts.extend(self.open_questions)
        parts.extend(self.observations)
        return "\n".join(parts)


def _digest(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def _canonical_arguments(arguments: dict[str, Any]) -> str:
    """The arguments of an action, with the volatile parts left in.

    The signature decides whether two actions are "the same action". A request
    to a different URL is a different action; the same URL twice is the same
    action and its repetition is worth noticing.
    """
    return json.dumps(arguments or {}, ensure_ascii=False, sort_keys=True, default=str)


def score_scenes(text: str, skills: list[SkillManifest]) -> list[tuple[str, int]]:
    """Which technique classes the run's own text looks like.

    The keywords and the matching rules are the ones the skill router already
    uses, so a scene means the same thing here as it does at solve time.
    """
    lowered = (text or "").lower()
    scored: list[tuple[str, int]] = []
    for skill in skills:
        if skill.name == "ctf-router":
            continue
        score = 0
        for keyword in (skill.matchers or {}).get("keywords", []):
            if SkillRouter._keyword_matches(str(keyword).lower(), lowered):
                score += 3
        if score > 0:
            scored.append((skill.name, score))
    scored.sort(key=lambda item: (-item[1], len(item[0])))
    return scored


def _load_attempts(attempts_dir: Path | None) -> list[dict[str, Any]]:
    """The persisted attempts of a run, oldest first."""
    if attempts_dir is None or not attempts_dir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(attempts_dir.glob("A-*.json")):
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def _host_port(arguments: dict[str, Any]) -> list[str]:
    """The target addresses this run talked to."""
    found: list[str] = []
    for value in (arguments or {}).values():
        if not isinstance(value, str):
            continue
        for match in re.finditer(r"https?://([^/\s\"']+)", value):
            found.append(match.group(1))
    return found


def _rationale(record: dict[str, Any]) -> list[str]:
    """The reasoning the model wrote next to an observation.

    A candidate carries its derivation as a free text entry among its
    evidence references; that text is the run's own account of why the answer
    is the answer, and it is what the reflection reads.
    """
    out: list[str] = []
    for value in (record.get("evidence_refs") or []):
        text = str(value)
        if text.startswith("artifact://"):
            continue
        if len(text) >= 20:
            out.append(text)
    derivation = str(record.get("derivation_ref") or "").strip()
    if derivation and not derivation.startswith("artifact://") and len(derivation) >= 20:
        out.append(derivation)
    return out


_BOILERPLATE_NOTES = (
    "候选出现在工具输出中",
    "候选没有对应的观察证据",
    "候选由模型提出",
)


def _useful_note(text: str) -> bool:
    value = (text or "").strip()
    if len(value) < 12:
        return False
    return not any(value.startswith(prefix) for prefix in _BOILERPLATE_NOTES)


def _event_data(event: dict[str, Any]) -> dict[str, Any]:
    """Events from the file log use ``data``; rows from SQLite use ``payload``."""
    data = event.get("data")
    if data is None:
        data = event.get("payload")
    return data if isinstance(data, dict) else {}


def _snapshot_context(state_path: Path | None) -> dict[str, Any]:
    if state_path is None or not state_path.exists():
        return {}
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    context = state.get("context") if isinstance(state, dict) else None
    return context if isinstance(context, dict) else {}


def _store_notes(store: Any, run_id: str) -> list[str]:
    reader = getattr(store, "notes", None)
    if not callable(reader):
        return []
    try:
        rows = reader(run_id) or []
    except Exception:  # noqa: BLE001 - notes are optional evidence
        return []
    out: list[str] = []
    for row in rows:
        if isinstance(row, dict):
            text = str(row.get("text") or "")
            if _useful_note(text):
                out.append(text)
    return out


def _challenge_id_for(store: Any, snapshot: dict[str, Any]) -> str:
    value = str(snapshot.get("challenge_id") or "").strip()
    if value:
        return value
    task_id = str(snapshot.get("task_id") or "").strip()
    reader = getattr(store, "get_task", None)
    if task_id and callable(reader):
        try:
            task = reader(task_id) or {}
            value = str(task.get("challenge_id") or "").strip()
            if value:
                return value
        except Exception:  # noqa: BLE001 - a missing task keeps the task id only
            pass
    return ""


def _reason_texts(value: Any, limit: int = 6) -> list[str]:
    """Read rejection/failure reasons from whichever shape the event used."""
    out: list[str] = []
    if isinstance(value, str):
        text = value.strip()
        if text:
            out.append(text[:500])
    elif isinstance(value, (list, tuple)):
        for item in value[:limit]:
            out.extend(_reason_texts(item, limit=limit))
    elif isinstance(value, dict):
        for key in ("reason", "message", "error", "detail", "summary", "rejection"):
            if value.get(key):
                out.extend(_reason_texts(value.get(key), limit=limit))
        trace = value.get("trace")
        if isinstance(trace, dict):
            out.extend(_reason_texts(trace, limit=limit))
    return out[:limit]


def _state_candidates(state_path: Path | None) -> list[dict[str, Any]]:
    """The candidates as the run's own state file holds them."""
    if state_path is None or not state_path.exists():
        return []
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    candidates = state.get("candidates") if isinstance(state, dict) else None
    return [c for c in (candidates or []) if isinstance(c, dict)]


def extract_trajectory(
    store: Any,
    run_id: str,
    *,
    attempts_dir: Path | None = None,
    state_path: Path | None = None,
    verdict: str | None = None,
    skills: list[SkillManifest] | None = None,
) -> Trajectory:
    """Read one finished run back and summarise what it did."""
    from ..evaluation.records import all_events

    events = all_events(store, run_id)
    snapshot = store.snapshot(run_id) or {}
    challenge_id = _challenge_id_for(store, snapshot)
    traj = Trajectory(
        run_id=run_id,
        task_id=str(snapshot.get("task_id") or ""),
        challenge_id=challenge_id,
        model_id=str(snapshot.get("model_id") or ""),
        status=str(snapshot.get("status") or ""),
        stop_code=snapshot.get("stop_code"),
        verification=str(snapshot.get("verification_status") or ""),
        verdict=str(verdict or ""),
        event_count=len(events),
    )

    candidates = store.candidates(run_id)
    traj.candidate_count = len(candidates)
    for candidate in candidates:
        value = str(candidate.get("candidate_value") or "")
        if value:
            traj.candidate = value
            traj.secrets.append(value)
        traj.notes.extend(_rationale(candidate))
        candidate_note = str(candidate.get("notes") or "")
        if _useful_note(candidate_note):
            traj.notes.append(candidate_note)
        if str(candidate.get("independent_verdict") or "").lower() == "rejected":
            traj.candidate_status = "rejected"
        elif str(candidate.get("independent_verdict") or "").lower() in ("accepted", "verified"):
            traj.candidate_status = "verified"
        elif str(candidate.get("format_verdict") or "").lower() == "valid" and not traj.candidate_status:
            traj.candidate_status = "unverified"

    # The in-memory state keeps the model's own derivation next to the
    # candidate; the database row does not, so the file is read too.
    for candidate in _state_candidates(state_path):
        traj.notes.extend(_rationale(candidate))
        note = str(candidate.get("notes") or "")
        if _useful_note(note):
            traj.notes.append(note)
    traj.notes.extend(_store_notes(store, run_id))

    context = _snapshot_context(state_path)
    for item in context.get("verified_facts") or []:
        text = str(item.get("statement") if isinstance(item, dict) else item or "").strip()
        if text:
            traj.facts.append(text)
    for item in context.get("open_questions") or []:
        text = str(item or "").strip()
        if text:
            traj.open_questions.append(text)
    for item in context.get("recent_observations") or []:
        text = str(item or "").strip()
        if text:
            traj.observations.append(text)

    # --- the actions ---
    tool_events: dict[str, dict[str, Any]] = {}
    assessments: list[dict[str, Any]] = []
    for event in events:
        kind = event.get("event_type")
        data = _event_data(event)
        if kind == "tool.completed":
            call_id = str(data.get("tool_call_id") or "")
            tool_events[call_id] = data
        elif kind == "progress.assessed":
            assessments.append(data)
        elif kind == "validation.recorded":
            verdict_value = str(data.get("verdict") or "").upper()
            if verdict_value == "REJECTED":
                traj.candidate_status = "rejected"
                for text in _reason_texts(data.get("rejections")) + _reason_texts(
                        {key: data.get(key) for key in ("reason", "message", "error", "detail", "trace")}):
                    if text not in traj.rejection_reasons:
                        traj.rejection_reasons.append(text)
            elif verdict_value == "VERIFIED":
                traj.candidate_status = "verified"
        elif kind == "run.failed":
            traj.error = str(data.get("error") or data.get("reason") or "")
            for text in _reason_texts({key: data.get(key)
                                       for key in ("error", "reason", "message", "detail")}):
                if text not in traj.rejection_reasons:
                    traj.rejection_reasons.append(text)
        elif kind == "run.exhausted":
            for text in _reason_texts(data.get("reason")):
                if text not in traj.rejection_reasons:
                    traj.rejection_reasons.append(text)
        elif kind == "run.stopped":
            for text in _reason_texts(data.get("reason")):
                if text not in traj.rejection_reasons:
                    traj.rejection_reasons.append(text)

    attempts = _load_attempts(attempts_dir)
    traj.attempts_count = len(attempts)
    steps: list[Step] = []
    for index, attempt in enumerate(attempts):
        action = attempt.get("action") or {}
        arguments = action.get("arguments") or {}
        tool = str(action.get("tool") or "")
        summary = str(attempt.get("observation_summary") or "")
        traj.notes.extend(_rationale(attempt))
        for value in (arguments or {}).values():
            if isinstance(value, str) and len(value) >= 12 and re.search(
                    r"(?i)(token|password|passwd|secret|cookie|authorization)", value):
                traj.secrets.append(value[:120])
        steps.append(Step(
            index=index,
            tool=tool,
            arguments=arguments,
            status=str(attempt.get("outcome") or ""),
            summary=summary,
            signature=_digest(f"{tool}|{_canonical_arguments(arguments)}"),
            digest=_digest(summary),
            artifact_refs=list(attempt.get("artifact_refs") or []),
        ))
    if not steps:
        # No attempt files: rebuild the actions from the tool events alone.
        for index, (call_id, data) in enumerate(tool_events.items()):
            steps.append(Step(
                index=index,
                tool=str(data.get("tool") or ""),
                status=str(data.get("status") or ""),
                summary=str(data.get("summary") or "")[:600],
                signature=_digest(str(data.get("tool") or "")),
                digest=_digest(str(data.get("summary") or "")),
                artifact_refs=list(data.get("artifact_refs") or []),
            ))

    # The progress verdicts arrive in action order; they tell us which
    # actions produced nothing new.
    for position, step in enumerate(steps):
        if position >= len(assessments):
            break
        assessment = assessments[position]
        step.state = str(assessment.get("state") or "")
        step.repeat_count = int(assessment.get("repeat_count") or 0)

    traj.steps = steps
    traj.tool_calls = len(steps)
    traj.repeats = _repeat_groups(steps)

    from .lesson import collect_reflected_secrets

    for step in steps:
        for host in _host_port(step.arguments):
            if host not in traj.secrets:
                traj.secrets.append(host)
        for secret in collect_reflected_secrets(step.arguments):
            if secret not in traj.secrets:
                traj.secrets.append(secret)

    # The rationale the model wrote next to the candidate is the closest thing
    # to a written rationale the run has; keep it, it is what makes the
    # reflection worth more than the deterministic fallback.
    seen_notes: set[str] = set()
    unique_notes: list[str] = []
    for note in traj.notes:
        text = note.strip()
        if len(text) < 20 or text in seen_notes:
            continue
        seen_notes.add(text)
        unique_notes.append(text[:1200])
    traj.notes = unique_notes[:6]

    # --- the outcome the harness can see ---
    traj.outcome = _classify_outcome(traj)

    # --- the decisive step ---
    seen_decisive: set[int] = set()
    for candidate in candidates:
        first_seen = str(candidate.get("first_seen_attempt_id") or "")
        if first_seen:
            for step in steps:
                attempt_id = str(
                    (attempts[step.index].get("attempt_id") if step.index < len(attempts) else "") or ""
                )
                if attempt_id == first_seen and step.index not in seen_decisive:
                    traj.decisive.append(step.index)
                    seen_decisive.add(step.index)
                    for neighbour in (step.index - 1, step.index - 2, step.index + 1):
                        if 0 <= neighbour < len(steps) and neighbour not in seen_decisive:
                            traj.decisive.append(neighbour)
                            seen_decisive.add(neighbour)
    if traj.candidate:
        needle = traj.candidate
        for step in steps:
            if needle in step.summary and step.index not in seen_decisive:
                traj.decisive.append(step.index)
                seen_decisive.add(step.index)
    if not traj.decisive and steps:
        # A failure story's decisive moment is usually its tail; a single last
        # step is still useful when the trajectory is short.
        traj.decisive.extend(index for index in range(max(0, len(steps) - 3), len(steps)))
    traj.decisive = sorted(set(traj.decisive))

    # --- usage ---
    usage = store.usage_summary(run_id) or {}
    traj.tokens = int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0)
    traj.model_requests = int(usage.get("requests") or 0)

    # --- the scene classes ---
    if skills:
        traj.scenes = score_scenes(traj.text(), skills)
    return traj


def _classify_outcome(traj: Trajectory) -> str:
    """The narrowest truthful label for how the run ended."""
    verdict = traj.verdict.strip().lower()
    if verdict == "solved":
        return OUTCOME_VERIFIED
    if verdict == "invalid_delivery":
        return OUTCOME_REJECTED
    if verdict == "unsolved":
        return OUTCOME_UNVERIFIED

    status = traj.status.strip().upper()
    verification = traj.verification.strip().upper()
    if status == "SUCCEEDED" and verification == "VERIFIED":
        return OUTCOME_VERIFIED
    if verification == "REJECTED" or traj.candidate_status == "rejected":
        return OUTCOME_REJECTED
    status_map = {
        "FAILED": OUTCOME_FAILED,
        "EXHAUSTED": OUTCOME_EXHAUSTED,
        "STOPPED": OUTCOME_STOPPED,
        "CANCELLED": OUTCOME_CANCELLED,
        "INTERRUPTED": OUTCOME_INTERRUPTED,
    }
    if status in status_map:
        return status_map[status]
    if status == "SUCCEEDED":
        return OUTCOME_UNVERIFIED
    if traj.candidate:
        return OUTCOME_UNVERIFIED
    return OUTCOME_NO_DELIVERY


def _repeat_groups(steps: list[Step]) -> list[dict[str, Any]]:
    """The actions that were executed more than once.

    A repetition only matters when it bought nothing: the same action with the
    same observation is the classic way a run burns its budget.
    """
    groups: dict[str, list[Step]] = {}
    for step in steps:
        groups.setdefault(step.signature, []).append(step)
    out: list[dict[str, Any]] = []
    for signature, members in groups.items():
        if len(members) < 2:
            continue
        digests = {member.digest for member in members}
        out.append({
            "tool": members[0].tool,
            "signature": signature,
            "count": len(members),
            "same_observation": len(digests) == 1,
            "states": [member.state for member in members],
            "first_index": members[0].index,
            "indices": [member.index for member in members],
        })
    out.sort(key=lambda item: (-item["count"], item["tool"]))
    return out

