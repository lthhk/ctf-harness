"""The harness must not carry a level's recipe, and must not guess its oracle.

Two defects this pins down, both observed in a real run:

1. The orchestrator asserted "this level is a boolean/time oracle" from a loose
   regex on the response text, and on that guess refused the model's own probes
   and ordered it to write a specific script. On a level with no injection at all
   that steered the run into a dead end and it ended unsolved.
2. The same blocks carried level-specific paths, payloads, script names and
   knowledge query terms, plus a hardcoded tool-call budget.

Recipes belong in the knowledge base; the harness may describe the shape of a
problem and route the model to the corpus, never hand over the answer.
"""
from __future__ import annotations

import inspect

from ctf_harness.core import orchestrator as module

#: Text that only makes sense against one target, or that hands over a recipe.
FORBIDDEN_IN_ORCHESTRATOR = (
    "natas_webpass",       # a path on one target
    "blind.py",            # a script name from one level's recipe
    "GIF89a",              # one level's upload bypass
    "index-source.html",   # one target's source endpoint
    "布尔预言",             # an oracle diagnosis the harness cannot know
    "natas 盲注",           # a knowledge query term for one target
    "natas xor",
    "natas base64",
    "natas 命令替换",
    "natas upload",
    "natas sqli",
)


def test_the_orchestrator_carries_no_level_specific_recipe():
    source = inspect.getsource(module)
    hits = [needle for needle in FORBIDDEN_IN_ORCHESTRATOR if needle in source]
    assert hits == [], f"level-specific text left in the orchestrator: {hits}"


def test_the_stalled_probe_refusal_does_not_diagnose_an_oracle():
    """The refusal must say what happened, not what kind of level this is."""
    source = inspect.getsource(module.Orchestrator.solve)
    assert "blind = any(" not in source, "the oracle-guessing branch is back"
    assert "oracle_probes" not in source, "the oracle probe counter is back"
    # The generic refusal is still there: same request, same result, no new
    # information, so it is not executed again.
    assert "已经连续" in source and "没有任何新信息" in source


def test_no_hardcoded_tool_budget_in_advice():
    """A budget number in a hint is wrong under any other profile."""
    source = inspect.getsource(module)
    assert "工具调用只有 60 次" not in source
