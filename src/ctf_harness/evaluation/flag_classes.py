"""Classify a candidate by what it actually is.

A value that appears in the target's bytes is *provenance*, not a solution:
the page may present it as a decoy, and the shape check may accept a value
that is not the answer. Only an independent verdict (`accepted`) counts as a
solve; everything else is reported with the class it belongs to.

The classes are deterministic and derived from the run's own records, so the
same run always produces the same classification.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from ..reference_guard import flag_source_hint, value_called_decoy

# A shape that is obviously a placeholder rather than an answer.
PLACEHOLDER_PATTERN = re.compile(r"^(?i:flag)\{(\.\.\.|test\d*|xxx+|\?+)\}$")

# The sample answers that live in the reference corpus.
SAMPLE_MARKER = "th14_1s_m3_fl4g"

# Classes, in the order a candidate is tested.
VERIFIED = "verified"
DECOY = "decoy"
TARGET_UNVERIFIED = "target-unverified"
TARGET_MALFORMED = "target-malformed"
SAMPLE_FLAG = "sample-flag"
MODEL_PROPOSED = "model-proposed"
PLACEHOLDER = "placeholder"
NONE = "none"

#: Only this class is a solution.
SOLVED_CLASSES = frozenset({VERIFIED})

#: The classes that mean "the value came out of the target's bytes".
TARGET_CLASSES = frozenset({DECOY, TARGET_UNVERIFIED, TARGET_MALFORMED})


def decoy_suspected(text: str, value: str = "") -> bool:
    """True when the page presents the value as a decoy.

    Only evidence *about the value* counts. Prose that points at another file
    ("read the real flag file") describes the challenge, not the value on
    screen: a page can show the real flag and still explain how it is read.
    """
    return value_called_decoy(text, value)


def is_sample_answer(value: str) -> bool:
    """True when the value is one of the reference corpus sample answers."""
    return SAMPLE_MARKER in (value or "").lower()


def is_placeholder(value: str) -> bool:
    """True when the value is a shape with no content."""
    return bool(PLACEHOLDER_PATTERN.match((value or "").strip()))


def _edit_distance(left: str, right: str) -> int:
    """The number of single character edits between two strings."""
    if left == right:
        return 0
    if not left:
        return len(right)
    if not right:
        return len(left)
    previous = list(range(len(right) + 1))
    for i, lchar in enumerate(left, start=1):
        current = [i]
        for j, rchar in enumerate(right, start=1):
            current.append(min(
                previous[j] + 1,
                current[j - 1] + 1,
                previous[j - 1] + (lchar != rchar),
            ))
        previous = current
    return previous[-1]


def transcription_mismatch(candidate: str, text: str, regex: str = "") -> str | None:
    """The value in `text` that the candidate was copied from, if any.

    A candidate that differs from a value in the observation by one or two
    characters is a transcription error: it is neither a new answer nor
    evidence. The exact string is returned so the caller can point the model
    back at the value it already has.
    """
    if not candidate or not text:
        return None
    pattern = regex or r"(?i)\bflag\{[^}\n]{1,200}\}"
    try:
        found = [m.group(0) for m in re.finditer(pattern, text)]
    except re.error:
        return None
    best: tuple[int, str] | None = None
    for value in dict.fromkeys(found):
        if value == candidate:
            return None
        distance = _edit_distance(candidate, value)
        if distance <= 2 and (best is None or distance < best[0]):
            best = (distance, value)
    return best[1] if best else None


@dataclass(frozen=True)
class CandidateClass:
    """The class of one candidate and why it got that class."""

    flag_class: str
    candidate_id: str = ""
    value: str = ""
    origin: str = ""
    reason: str = ""

    @property
    def solved(self) -> bool:
        return self.flag_class in SOLVED_CLASSES

    @property
    def from_target(self) -> bool:
        return self.flag_class in TARGET_CLASSES


def classify_candidate(candidate: dict[str, Any], page_text: str = "") -> CandidateClass:
    """Classify one candidate record.

    `page_text` is the text of the artifact the value was first seen in; it is
    what tells a decoy from a genuine value.
    """
    value = str(candidate.get("candidate_value") or "")
    origin = str(candidate.get("origin") or "")
    shape = str(candidate.get("format_verdict") or "")
    independent = str(candidate.get("independent_verdict") or "")
    candidate_id = str(candidate.get("candidate_id") or "")

    if not value:
        return CandidateClass(NONE, candidate_id, value, origin, "候选为空")
    if is_sample_answer(value):
        return CandidateClass(SAMPLE_FLAG, candidate_id, value, origin,
                              "值来自参考资料的样例答案，不是解")
    if independent == "accepted":
        return CandidateClass(VERIFIED, candidate_id, value, origin,
                              "独立验收通过")
    if origin in ("target_observed", "derived"):
        if shape != "valid":
            return CandidateClass(TARGET_MALFORMED, candidate_id, value, origin,
                                  "值来自目标但形状不符合交付要求")
        if decoy_suspected(page_text, value):
            return CandidateClass(DECOY, candidate_id, value, origin,
                                  "页面明确称该值为诱饵，不是真实答案")
        if flag_source_hint(page_text):
            return CandidateClass(TARGET_UNVERIFIED, candidate_id, value, origin,
                                  "值来自目标字节；页面提到另有 flag 来源，未经独立验收")
        return CandidateClass(TARGET_UNVERIFIED, candidate_id, value, origin,
                              "值来自目标字节，但未经独立验收")
    if is_placeholder(value):
        return CandidateClass(PLACEHOLDER, candidate_id, value, origin,
                              "只有形状没有内容")
    if origin == "reference_example":
        return CandidateClass(SAMPLE_FLAG, candidate_id, value, origin,
                              "值来自参考资料")
    if origin == "reflected_input":
        return CandidateClass(MODEL_PROPOSED, candidate_id, value, origin,
                              "值是本方请求被回显的，不是目标给出的")
    return CandidateClass(MODEL_PROPOSED, candidate_id, value, origin,
                          "值由模型自行提出，没有目标证据")


def classify_run(candidates: Iterable[dict[str, Any]],
                 pages: dict[str, str] | None = None) -> list[CandidateClass]:
    """Classify every candidate of a run."""
    pages = pages or {}
    out: list[CandidateClass] = []
    for candidate in candidates:
        ref = str(candidate.get("first_seen_artifact_ref") or "")
        out.append(classify_candidate(candidate, pages.get(ref, "")))
    return out


def read_pages(run_dir: Path, candidates: Iterable[dict[str, Any]]) -> dict[str, str]:
    """The text of the artifacts the candidates were first seen in."""
    pages: dict[str, str] = {}
    for candidate in candidates:
        ref = str(candidate.get("first_seen_artifact_ref") or "")
        if not ref or ref in pages:
            continue
        digest = ref.rsplit("/", 1)[-1]
        path = run_dir / "artifacts" / "sha256" / digest
        if path.is_file():
            pages[ref] = path.read_text(encoding="utf-8", errors="replace")
    return pages


def summarize(classes: Iterable[CandidateClass]) -> dict[str, int]:
    """How many candidates of each class."""
    counts: dict[str, int] = {}
    for item in classes:
        counts[item.flag_class] = counts.get(item.flag_class, 0) + 1
    return counts


def solved_count(classes: Iterable[CandidateClass]) -> int:
    """How many candidates are a solution."""
    return sum(1 for item in classes if item.solved)
