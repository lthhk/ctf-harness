"""The reference corpus keeps its sample answers, and the model never sees them.

The sample answers in `docs/knowledge` are the control-side canary: they must
survive in the files (so a submitted copy can still be recognised) and they
must not reach the model (so a copy cannot look like a solve).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from ctf_harness.config import PROJECT_ROOT
from ctf_harness.reference_guard import (
    example_answers,
    is_example_answer,
    redact_examples,
)


@pytest.mark.skipif(
    (not (PROJECT_ROOT / "knowledge").is_dir() or not (PROJECT_ROOT / "docs" / "knowledge").is_dir()),
    reason="private knowledge corpus is not shipped",
)
def test_the_sample_answer_stays_in_the_corpus_and_leaves_the_model_context():
    raw = (PROJECT_ROOT / "docs/knowledge/1.Web-文件包含漏洞.md").read_text(encoding="utf-8")
    assert "flag{th14_1s_m3_fl4g}" in raw, "the control-side canary must survive"
    assert "th14_1s_m3_fl4g" not in redact_examples(raw)
    assert "th14_1s_m3_fl4g" in raw


@pytest.mark.skipif(
    (not (PROJECT_ROOT / "knowledge").is_dir() or not (PROJECT_ROOT / "docs" / "knowledge").is_dir()),
    reason="private knowledge corpus is not shipped",
)
def test_a_redacted_copy_is_still_recognised_as_a_sample():
    answers = example_answers(PROJECT_ROOT)
    assert any("th14_1s_m3_fl4g" in answer for answer in answers)
    assert is_example_answer("flag{th14_1s_m3_fl4g}", PROJECT_ROOT)


def test_the_redaction_keeps_the_shape_of_the_placeholder():
    redacted = redact_examples("see flag{th14_1s_m3_fl4g} for an example")
    assert "flag[EXAMPLE_REDACTED]" in redacted
    assert "th14_1s_m3_fl4g" not in redacted
