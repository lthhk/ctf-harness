"""The JSFuck encoder must produce payloads that actually run.

A filter that strips `[0-9a-zA-Z<>]` leaves punctuation only, and the model
was writing 3000-character payloads by hand and getting them subtly wrong.
The encoder is only worth having if its output executes, so the tests run it.
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from ctf_harness.tools import jsfuck


def test_the_payload_uses_only_the_six_characters():
    payload = jsfuck.encode("alert(1)")
    assert set(payload) <= set("[]()!+")
    assert jsfuck.validate(payload) == []


def test_quotes_and_unmapped_characters_are_encoded():
    for code in ('alert("XSS")', 'alert("~^|")', "globalThis.__pwned=42"):
        payload = jsfuck.encode(code)
        assert set(payload) <= set("[]()!+"), code
        assert jsfuck.validate(payload) == [], code


def test_execute_false_yields_the_code_string_not_a_call():
    assert jsfuck.encode("alert(1)", execute=False) != jsfuck.encode("alert(1)")


def test_empty_code_is_empty():
    assert jsfuck.encode("") == ""


def test_validate_reports_illegal_characters_and_unbalanced_brackets():
    assert any("illegal" in problem for problem in jsfuck.validate("alert(1)"))
    assert any("unbalanced" in problem for problem in jsfuck.validate("[]["))


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("code,expected", [
    ("alert(1)", "[1]"),
    ('alert("XSS")', '["XSS"]'),
    ("globalThis.__pwned=42", "42"),
])
def test_the_payload_executes_in_node(code: str, expected: str):
    payload = jsfuck.encode(code)
    script = (
        "globalThis.alert=(...a)=>console.log('ALERT',JSON.stringify(a));"
        + payload
        + ";console.log('VALUE',globalThis.__pwned===undefined?'':globalThis.__pwned);"
    )
    done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-400:]
    assert expected in done.stdout or f"ALERT {expected}" in done.stdout, done.stdout
