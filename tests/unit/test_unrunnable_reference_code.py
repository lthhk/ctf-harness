"""A reference snippet that cannot compile must not look like a recipe.

The imported corpus carries Python 2 `print` statements and pseudo-code in
```python fences. A model that copies one gets a SyntaxError and blames its own
transcription, so the snippet is marked instead.
"""
from __future__ import annotations

from ctf_harness.reference_guard import flag_unrunnable_code, redact_examples


def test_a_runnable_block_is_left_alone():
    text = "```python\nimport base64\nprint(base64.b64encode(b'x'))\n```"
    assert flag_unrunnable_code(text) == text


def test_a_python2_block_is_marked():
    text = "```python\nprint 'hello'\n```"
    marked = flag_unrunnable_code(text)
    assert "不是可直接运行的脚本" in marked
    assert "```python" in marked


def test_a_block_with_a_syntax_error_is_marked():
    text = "```python\ndef f(:\n    pass\n```"
    assert "不是可直接运行的脚本" in flag_unrunnable_code(text)


def test_prose_without_a_code_block_is_untouched():
    text = "先读源码，再决定用哪一招。"
    assert flag_unrunnable_code(text) == text


def test_the_example_redaction_still_works():
    assert "flag[EXAMPLE_REDACTED]" in redact_examples("答案是 flag{abc123}")
