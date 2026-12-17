"""Accept a value the target itself produced.

A black-box task never tells the harness what the answer is: it says only what
the deliverable looks like.  The one thing that can still be checked is whether
the target itself produced the value.  A value the model made up cannot appear
in the bytes the target returned, so "the value is in the target's own output"
is the verdict - and it is the same rule for every task of this kind.

The rule only ever looks at what the target returned.  It never compares the
value against an expected answer, so it cannot leak one, and it does not need
to know what family the task belongs to.
"""
from __future__ import annotations

import json
from typing import Any, Iterable

#: The artifact kinds that hold what the target returned.  The model's own
#: files and the harness's own knowledge are not the target's output.
TARGET_ARTIFACT_KINDS = ("network_exchange", "tool_output", "debugger_observation")

#: The version of the rule, recorded with every verdict it produces.
TARGET_OUTPUT_VERSION = "target-output-1.0"


def _action_of(attempt: Any) -> Any:
    """The action of an attempt, as the object or as the stored record."""
    return getattr(attempt, "action", None)


def _sent_text(attempt: Any) -> str:
    """Everything the model put into the request that produced these artifacts."""
    action = _action_of(attempt)
    if action is None:
        return ""
    if isinstance(action, dict):
        arguments = action.get("arguments") or {}
    else:
        arguments = getattr(action, "arguments", None) or {}
    try:
        return json.dumps(arguments, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(arguments)


def _tool_name(attempt: Any) -> str:
    """The tool the attempt called."""
    action = _action_of(attempt)
    if isinstance(action, dict):
        # A recorded action spells the tool "tool"; the model-facing shape
        # spells it "tool_name".  Both are read, so the guard on the model's
        # own files is not dead code that lets a value pass as the target's.
        return str(action.get("tool") or action.get("tool_name") or "")
    return str(getattr(action, "tool_name", "") or "")


#: Tools that only show the model its own files.  What they print is not
#: something the target said.
_OWN_FILES_TOOLS = frozenset({"workspace.search"})


def find_in_target_output(candidate: str, artifacts: Any, attempts: Iterable[Any],
                          kinds: tuple[str, ...] = TARGET_ARTIFACT_KINDS,
                          markers: Iterable[str] = ()) -> str | None:
    """The artifact that carries the value, or None when the target never said it.

    ``artifacts`` is the run's artifact store and ``attempts`` the attempts
    that refer to its artifacts.  A page may hide the deliverable behind
    placeholders that have the shape of the value; those bytes are the judge's
    own secret, so the caller names them and they are left alone.

    A string the model sent and the target handed back is not the target's
    finding, so the request behind each artifact is checked first.
    """
    if not candidate or artifacts is None:
        return None
    needle = candidate.encode("utf-8")
    hidden = [m.encode("utf-8") for m in markers if isinstance(m, str) and m]
    sent_by: dict[str, str] = {}
    tool_by: dict[str, str] = {}
    for attempt in attempts or ():
        sent = _sent_text(attempt)
        tool = _tool_name(attempt)
        for uri in (getattr(attempt, "artifact_refs", None) or []):
            sent_by.setdefault(uri, sent)
            tool_by.setdefault(uri, tool)
    try:
        items = list(artifacts.all_artifacts())
    except Exception:  # noqa: BLE001 - an unreadable store is not a verdict
        return None
    for meta in items:
        if meta.kind not in kinds:
            continue
        uri = meta.uri
        if tool_by.get(uri, "") in _OWN_FILES_TOOLS:
            # The harness's own view of the model's files is not the target.
            continue
        try:
            data = artifacts.get(uri) or b""
        except Exception:  # noqa: BLE001
            continue
        if hidden and any(marker in data for marker in hidden):
            continue
        if candidate in sent_by.get(uri, ""):
            # The target handed our own string back; that is not a finding.
            continue
        if needle in data:
            return uri
    return None
