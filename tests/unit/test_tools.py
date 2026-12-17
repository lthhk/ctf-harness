"""P0/P1 unit tests: tool schema, path confinement, action parsing, flag validator."""
import pytest

from ctf_harness.tools.registry import ToolRegistry
from ctf_harness.tools.workspace import Workspace, PathEscapeError
from ctf_harness.tools.schema import parse_action
from ctf_harness.verify.flag_validator import LocalFlagValidator
from ctf_harness.verify.format_validator import describe_format_mismatch
from ctf_harness.config import Settings


@pytest.mark.p0
def test_tool_schema_validation():
    reg = ToolRegistry(Settings.load())
    assert reg.validate_arguments("sandbox.exec", {
        "argv": ["python3"], "cwd": ".", "timeout_seconds": 30, "stdin_text": None,
    }) == []
    assert reg.validate_arguments("sandbox.exec", {"argv": []})  # minItems violated
    assert reg.validate_arguments("sandbox.exec", {
        "argv": ["x"], "cwd": ".", "timeout_seconds": 30, "stdin_text": None, "evil": 1,
    })  # additionalProperties


@pytest.mark.p0
def test_tool_schema_defaults():
    reg = ToolRegistry(Settings.load())
    args = reg.with_defaults("workspace.read", {"path": "x"})
    assert args["offset"] == 0 and args["limit"] == 200


@pytest.mark.p0
def test_workspace_path_escape(tmp_path):
    ws = Workspace(tmp_path / "ws")
    with pytest.raises(PathEscapeError):
        ws.resolve("../outside")
    with pytest.raises(PathEscapeError):
        ws.resolve("/etc/passwd")


@pytest.mark.p0
def test_workspace_write_read(tmp_path):
    ws = Workspace(tmp_path / "ws")
    ws.write("scripts/a.py", "print(1)")
    assert "print(1)" in ws.read("scripts/a.py")


@pytest.mark.p0
def test_parse_action_discriminator():
    tc = parse_action('{"kind":"tool_call","goal":"g","tool_name":"workspace.list","arguments":{}}')
    assert tc.kind == "tool_call"
    fa = parse_action('{"kind":"finish","status":"candidate_found","candidate_flag":"flag{x}"}')
    assert fa.kind == "finish"
    with pytest.raises(ValueError):
        parse_action('{"kind":"bogus"}')


@pytest.mark.p0
def test_flag_validator_accept_reject():
    v = LocalFlagValidator()
    accepted = v.validate("flag{202411041337}", "local:rsa-basic", "R-1")
    assert accepted.status == "accepted"
    rejected = v.validate("flag{wrong}", "local:rsa-basic", "R-1")
    assert rejected.status == "rejected"
    assert "202411041337" not in rejected.model_dump_json()  # never leak answer
    assert v.format_valid("flag{202411041337}", r"^flag\{[^}]+\}$")


@pytest.mark.p0
def test_flag_validator_format_only():
    v = LocalFlagValidator()
    assert v.format_valid("flag{anything}", r"^flag\{[^}]+\}$")
    assert not v.format_valid("notaflag", r"^flag\{[^}]+\}$")


@pytest.mark.p0
def test_format_mismatch_hint_only_uses_public_shape():
    regex = r"FLAG\{[^}]+\}"
    hint = describe_format_mismatch("FLAG{abc", regex)
    assert hint and "结尾应为" in hint and "'}'" in hint
    assert describe_format_mismatch("FLAG{abc}", regex) is None
    assert "开头应为" in (describe_format_mismatch("flag{abc}", regex) or "")
    # No fixed literal head/tail in the regex -> no misleading guess.
    generic = describe_format_mismatch("ab", r"^[a-z]{3}$")
    assert generic and "长度 2" in generic and "结尾" not in generic
