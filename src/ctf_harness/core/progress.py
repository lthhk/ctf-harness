"""Progress assessment and bounded repetition (design doc §7.3, plan W6).

Tool execution and task progress are two different facts. HTTP 200 is not
progress; a first 404 may be. The tracker compares three things - the action,
the observation and the relevant environment state - and only calls a repeat a
stall when all three stay the same.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from ..models.tool import ToolCall

# Tools that only record run state; they never move the task forward.
STATE_ONLY_TOOLS = {"notes.update", "todo.update", "notes.list", "todo.list", "skill.list"}


def _canonical_request(action: ToolCall) -> dict[str, Any]:
    """The request a web call really makes.

    The same request written with a different percent-encoding is the same
    action: without this, a model that re-encodes one payload four ways
    looks like four new actions and the stall rule never fires.
    """
    import urllib.parse

    arguments = dict(action.arguments or {})
    url = str(arguments.get("url", ""))
    parsed = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    # Query parameters are part of the request, whether they were written into
    # the URL or passed as parameters.
    for key, value in (arguments.get("params") or {}).items():
        query.append((str(key), "" if value is None else str(value)))
    canonical_query = "&".join(
        f"{urllib.parse.quote(str(key), safe='')}={urllib.parse.quote(str(value), safe='')}"
        for key, value in sorted(query)
    )
    path = urllib.parse.unquote(parsed.path)
    canonical = urllib.parse.urlunsplit(
        (parsed.scheme.lower(), parsed.netloc.lower(), path, canonical_query, ""))
    # The headers are part of the request: the same URL with a different Host
    # header is a different action, and a request that only changes its Host
    # over and over is a loop, not an exploration.
    headers = {
        str(key).lower(): str(value)
        for key, value in sorted((arguments.get("headers") or {}).items())
        if str(key).strip()
    }
    # An explicit Cookie header, a JSON body and a raw byte body are part of
    # the request too.  Without them a request that only swaps its session
    # cookie -- the normal way to re-fetch a page with a fresh CSRF token --
    # looked like the very request the stall rule had already refused.
    cookies = {
        str(key): str(value)
        for key, value in sorted((arguments.get("cookies") or {}).items())
        if str(key).strip()
    }
    json_body = arguments.get("json")
    return {
        "method": str(arguments.get("method", "GET")).upper(),
        "url": canonical,
        "headers": headers,
        "data": str(arguments.get("data") or ""),
        "cookies": cookies,
        "json": json_body if isinstance(json_body, (dict, list)) else None,
        "body_base64": str(arguments.get("body_base64") or ""),
        "basic_auth": arguments.get("basic_auth") or None,
    }


def action_signature(action: ToolCall) -> str:
    """Tool name plus its arguments; values are kept, only ordering is normalised."""
    if action.tool_name == "web.request":
        payload = {"tool": action.tool_name, "request": _canonical_request(action)}
    else:
        payload = {"tool": action.tool_name, "arguments": action.arguments}
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def observation_digest(artifact_refs: list[str], summary: str,
                       fingerprint: str = "") -> str:
    """The observation identity: what the observation says, not its raw bytes.

    The fingerprint is preferred when the caller could compute one: it ignores
    the volatile parts of a response (timestamps, per-request tokens), so two
    identical retries really do look identical.  Without it the artifact hash
    is the identity, and a framework page that renders a clock in every
    response never repeats - which disables the whole stall rule.
    """
    if fingerprint:
        return fingerprint
    for ref in artifact_refs:
        if ref.startswith("artifact://sha256/"):
            return ref.rsplit("/", 1)[-1]
    return hashlib.sha256(summary.encode("utf-8")).hexdigest()


@dataclass
class ProgressAssessment:
    assessment_id: str
    action_signature: str
    observation_digest: str
    environment_digest: str
    # new_information | changed_state | unchanged | awaiting_change | unknown
    state: str
    basis: str
    repeat_count: int = 0
    recovery_used: bool = False
    references: list[str] = field(default_factory=list)

    def as_event(self) -> dict[str, Any]:
        return {
            "assessment_id": self.assessment_id,
            "action_signature": self.action_signature[:16],
            "observation_digest": self.observation_digest[:16],
            "environment_digest": self.environment_digest[:16],
            "state": self.state,
            "basis": self.basis,
            "repeat_count": self.repeat_count,
            "recovery_used": self.recovery_used,
            "references": self.references,
        }


class ProgressTracker:
    """Track repeated actions and decide when a run must stop repeating itself."""

    def __init__(self, hint_after: int = 2, recovery_after: int = 4,
                 max_awaiting: int = 6):
        self.hint_after = hint_after
        self.recovery_after = recovery_after
        self.max_awaiting = max_awaiting
        self._history: dict[str, list[tuple[str, str]]] = {}
        self._recovery_used: set[str] = set()
        self._hinted: set[str] = set()
        self._awaiting_counts: dict[str, int] = {}
        # How often an action was refused before it was even sent.  A model
        # that keeps choosing a refused action must not spend the rest of the
        # budget on it.
        self._rejections: dict[str, int] = {}
        self._counter = 0

    def assess(self, action: ToolCall, artifact_refs: list[str], summary: str,
               environment_digest: str, awaiting_change: bool = False,
               fingerprint: str = "") -> ProgressAssessment:
        """Judge one execution against the earlier ones with the same signature."""
        self._counter += 1
        signature = action_signature(action)
        digest = observation_digest(artifact_refs, summary, fingerprint)
        history = self._history.setdefault(signature, [])

        if action.tool_name in STATE_ONLY_TOOLS:
            state, basis = "unknown", "运行状态记录不构成任务进展"
            repeat = 0
        elif awaiting_change:
            count = self._awaiting_counts.get(signature, 0) + 1
            self._awaiting_counts[signature] = count
            state = "awaiting_change"
            basis = f"结果表示仍在等待（第 {count} 次，样本上限 {self.max_awaiting}）"
            repeat = count
        elif not history:
            state, basis = "new_information", "首次执行该动作"
            repeat = 1
        else:
            # Only the previous execution decides whether something changed.
            # Comparing against the whole history would make one environment
            # change mask every later repeat of the same action for ever.
            previous_obs, previous_env = history[-1]
            if previous_obs != digest:
                state, basis = "new_information", "观察内容与上一次不同"
                repeat = 1
            elif environment_digest and previous_env != environment_digest:
                state, basis = "changed_state", "相关环境状态较上一次发生变化"
                repeat = 1
            else:
                # The repeat count is the run of identical trailing entries.
                repeat = 1
                for obs, env in reversed(history):
                    if obs == digest and env == environment_digest:
                        repeat += 1
                    else:
                        break
                state = "unchanged"
                basis = f"动作、观察与环境状态连续 {repeat} 次未变化"

        history.append((digest, environment_digest))
        if len(history) > 8:
            del history[:-8]
        return ProgressAssessment(
            assessment_id=f"PA-{self._counter:04d}",
            action_signature=signature,
            observation_digest=digest,
            environment_digest=environment_digest,
            state=state,
            basis=basis,
            repeat_count=repeat,
            recovery_used=signature in self._recovery_used,
            references=list(artifact_refs[:3]),
        )

    def stalled_runs(self, action: ToolCall) -> int:
        """The length of the trailing run of identical observations.

        One means "the last execution was the first of its kind"; three means
        the same request has returned the same thing three times running.

        A hint in the context is easy to ignore.  After a few identical
        results the action itself has to be refused, because the model keeps
        choosing it: the same request returns the same page for ever.
        """
        signature = action_signature(action)
        history = self._history.get(signature)
        if not history or len(history) < 2:
            return 0
        obs, env = history[-1]
        count = 0
        for previous_obs, previous_env in reversed(history):
            if previous_obs == obs and previous_env == env:
                count += 1
            else:
                break
        return count

    def note_rejected(self, action: ToolCall) -> int:
        """Count a refusal of an action that was never sent.

        The stall rule refuses the same request over and over, and a model
        that ignores the refusal re-picks it every turn.  Without counting the
        refusals the run spends its whole budget on a request that is never
        executed.
        """
        signature = action_signature(action)
        count = self._rejections.get(signature, 0) + 1
        self._rejections[signature] = count
        return count

    def should_hint(self, assessment: ProgressAssessment) -> bool:
        """One hint after the second identical result."""
        if assessment.state != "unchanged" or assessment.repeat_count != self.hint_after:
            return False
        if assessment.action_signature in self._hinted:
            return False
        self._hinted.add(assessment.action_signature)
        return True

    def begin_recovery(self, assessment: ProgressAssessment) -> bool:
        """One bounded recovery decision per repeated action."""
        if assessment.state != "unchanged" or assessment.repeat_count < self.recovery_after:
            return False
        if assessment.action_signature in self._recovery_used:
            return False
        self._recovery_used.add(assessment.action_signature)
        return True

    def must_stop(self, assessment: ProgressAssessment) -> bool:
        """After recovery, the very same action again means the run must stop."""
        if assessment.state != "unchanged":
            return False
        if assessment.action_signature not in self._recovery_used:
            return False
        return assessment.repeat_count > self.recovery_after

    def awaiting_exhausted(self, assessment: ProgressAssessment) -> bool:
        return (assessment.state == "awaiting_change"
                and assessment.repeat_count >= self.max_awaiting)
