"""The console edits the configuration files; the files must survive the edit."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from ctf_harness.api.config_edit import ConfigEditError, overview, patch

FILES = ("models.yaml", "policy.yaml", "console.yaml")


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "proj"
    (root / "config").mkdir(parents=True)
    source = Path(__file__).resolve().parents[2] / "config"
    for name in FILES:
        shutil.copy(source / name, root / "config" / name)
    return root


def test_editing_one_value_leaves_the_rest_of_the_file_alone(project):
    before = (project / "config" / "models.yaml").read_text(encoding="utf-8")
    result = patch(project, "config/models.yaml", "qwen3-14b.context.max_model_len", 24576)
    assert result["changed"] is True
    after = (project / "config" / "models.yaml").read_text(encoding="utf-8")
    changed = [line for line in after.splitlines() if line not in before.splitlines()]
    assert changed == ["      max_model_len: 24576"]
    # the comments are the documentation of those numbers: they must survive
    assert sum(1 for line in after.splitlines() if line.strip().startswith("#")) == \
        sum(1 for line in before.splitlines() if line.strip().startswith("#"))


def test_the_previous_content_is_kept_as_a_backup(project):
    before = (project / "config" / "policy.yaml").read_text(encoding="utf-8")
    patch(project, "config/policy.yaml", "range.max_steps", 250)
    backup = project / "var" / "runtime" / "config_backup" / "policy.yaml"
    assert backup.is_file()
    assert backup.read_text(encoding="utf-8") == before


def test_a_value_of_the_wrong_type_is_refused(project):
    with pytest.raises(ConfigEditError, match="expected an integer"):
        patch(project, "config/models.yaml", "qwen3-14b.context.max_model_len", "not-a-number")
    with pytest.raises(ConfigEditError, match="expected a boolean"):
        patch(project, "config/models.yaml", "qwen3-14b.thinking_default", "maybe")
    assert "max_model_len" in (project / "config" / "models.yaml").read_text(encoding="utf-8")


def test_an_unknown_path_cannot_write_anything(project):
    for path in ("nope.context.max_model_len", "qwen3-14b.secret_field", "qwen3-14b"):
        with pytest.raises(ConfigEditError):
            patch(project, "config/models.yaml", path, 1)


def test_a_file_outside_the_editable_set_is_refused(project):
    with pytest.raises(ConfigEditError, match="not editable"):
        patch(project, "config/runtime_profiles.yaml", "base.allowed_tools", 1)


def test_the_overview_lists_the_fields_with_their_values(project):
    data = overview(project)
    assert set(data) == {"config/models.yaml", "config/policy.yaml", "config/console.yaml"}
    groups = {g["name"]: g for g in data["config/models.yaml"]["groups"]}
    assert "qwen3-14b" in groups
    fields = {f["path"]: f for f in groups["qwen3-14b"]["fields"]}
    assert fields["qwen3-14b.context.max_model_len"]["type"] == "int"
    assert fields["qwen3-14b.thinking_default"]["type"] == "bool"
    budget = {g["name"]: g for g in data["config/policy.yaml"]["groups"]}
    assert "range" in budget


def test_the_type_comes_from_the_value_the_file_holds(project):
    """A field keeps the type it has, not the type the table expects.

    `sse.poll_interval_s` is a float in console.yaml; the console must offer
    a number for it, and refuse a value that is not a number.
    """
    data = overview(project)
    fields = {f["path"]: f for f in data["config/console.yaml"]["groups"][0]["fields"]}
    assert fields["sse.poll_interval_s"]["type"] == "float"
    assert fields["api.port"]["type"] == "int"

    result = patch(project, "config/console.yaml", "sse.poll_interval_s", "0.25")
    assert result["value"] == 0.25
    assert "poll_interval_s: 0.25" in (project / "config" / "console.yaml").read_text(encoding="utf-8")

    with pytest.raises(ConfigEditError, match="expected a number"):
        patch(project, "config/console.yaml", "sse.poll_interval_s", "soon")


def test_an_integer_field_refuses_a_fraction(project):
    with pytest.raises(ConfigEditError, match="expected an integer"):
        patch(project, "config/console.yaml", "api.port", 8765.5)
