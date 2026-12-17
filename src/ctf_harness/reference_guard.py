"""Control-side guard for reference material.

Reference documents and skill bodies contain example answers. A model that copies
one and submits it looks like a solve, so two rules follow: example strings are
replaced before reference material reaches the model, and the original strings are
remembered control-side so a submitted candidate can be recognised as a sample.

Target responses are never touched: the real answer must reach the model intact.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

EXAMPLE_PATTERN = re.compile(r"(?i)\bflag\{[^}\n]{1,80}\}")
REDACTED = "flag[EXAMPLE_REDACTED]"
_SCAN_SUFFIXES = (".md", ".yaml", ".yml", ".txt")


def redact_examples(text: str) -> str:
    """Replace example answers in reference material with an obvious placeholder."""
    if not text:
        return text
    return EXAMPLE_PATTERN.sub(REDACTED, text)


_CODE_BLOCK = re.compile(r"```(?:python|py)\n(.*?)```", re.S)
_UNRUNNABLE = (
    "\n> ⚠️ 上面这段 python **不是可直接运行的脚本**（语法不通过，多半是 Python 2 的 "
    "`print` 语句或伪代码）。不要原样抄进 workspace.write：先把它改写成 Python 3，"
    "或改用 `sandbox.probe` 确认过的库自己重写。\n"
)


def flag_unrunnable_code(text: str) -> str:
    """Mark a reference snippet whose python block cannot compile.

    A snippet that does not compile is worse than no snippet: a model that
    copies it gets a SyntaxError and blames its own transcription. Saying so
    up front turns a dead end into a rewrite task.
    """
    if not text or "```python" not in text and "```py" not in text:
        return text
    for match in _CODE_BLOCK.finditer(text):
        try:
            compile(match.group(1), "<reference>", "exec")
        except SyntaxError:
            return text + _UNRUNNABLE
    return text


@lru_cache(maxsize=8)
def _example_index(root_str: str) -> frozenset[str]:
    root = Path(root_str)
    found: set[str] = set()
    for base in (root / "docs" / "knowledge", root / "knowledge", root / "skill_registry"):
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in _SCAN_SUFFIXES:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for match in EXAMPLE_PATTERN.finditer(text):
                found.add(match.group(0))
    return frozenset(found)


def example_answers(root: Path) -> set[str]:
    """Every example answer present in the reference corpus (control side only)."""
    return set(_example_index(str(root)))


def is_example_answer(value: str, root: Path) -> bool:
    """True when the value is an example answer taken from reference material."""
    if not value:
        return False
    lowered = value.strip().lower()
    return any(lowered == example.strip().lower() for example in example_answers(root))


#: The page shows a flag-shaped value and mentions that the answer lives
#: somewhere else (another file, "the real flag"). This is a *hint to keep
#: exploring*; it says nothing about whether the value on screen is fake.
FLAG_SOURCE_HINT = re.compile(
    r"(?i)\b(decoy|fake flag|not the (real )?flag|real flag file|read the real flag|"
    r"current flag file)\b|诱饵|假\s*flag|真实\s*flag\s*文件|读取真实"
)

#: The page says *this value* is not the answer. Only this is evidence
#: against the value: the wording has to be attached to the value, not to
#: the challenge description somewhere else on the page.
DECOY_VALUE_PATTERN = re.compile(
    r"(?i)(?:flag\{[^}\n]{0,120}\}\s*(?:is|=|:)?\s*(?:is\s+)?(?:a\s+|an\s+|the\s+)?"
    r"(?:decoy|fake|dummy|placeholder|sample)\b"
    r"|(?:decoy|fake|dummy|placeholder|sample)\s+(?:flag|value|token)\s*[:=]\s*flag\{)"
    r"|诱饵\s*flag\s*[:：=]|假\s*flag\s*[:：=]"
)


def flag_source_hint(text: str) -> bool:
    """True when the page points at another place to find the answer.

    The wording describes the challenge, not the value: a page can say "read
    the real flag file" while showing the real flag (the file it renders may
    be exactly the real one). So this is a hint for the model, never a verdict
    about the value.
    """
    return bool(FLAG_SOURCE_HINT.search(text or ""))


def value_called_decoy(text: str, value: str) -> bool:
    """True when the page presents *this value* as fake.

    The evidence has to be about the value itself. Prose such as "the current
    flag" or a code sample that mentions a decoy file describes the challenge;
    it does not prove that the value shown is a decoy, and treating it as one
    throws away correct answers.
    """
    if not text or not value:
        return False
    return bool(DECOY_VALUE_PATTERN.search(text)) and value in text
