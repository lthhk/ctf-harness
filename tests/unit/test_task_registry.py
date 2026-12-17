"""The task registry: the task file, importing it, creating and deleting tasks."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ctf_harness.adapters.task_catalog import TaskCatalogAdapter
from ctf_harness.config import Settings
from ctf_harness.service import InvalidArgument, NotFound, RunService
from ctf_harness.service.task_registry import (MODE_REQUIREMENTS, TEMPLATE_MODES, TaskRegistry,
                                               default_template, template)

CATALOG = {
    "version": 1,
    "mode": "natas",
    "tasks": [
        {"id": "alpha", "url": "http://alpha.example/", "username": "u", "password": "p",
         "next_level": 1, "goal": "g"},
        {"id": "beta", "url": "http://beta.example/", "username": "u", "password": "p",
         "next_level": 2, "goal": "g"},
    ],
}


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("CTF_HARNESS_HOME", str(tmp_path))
    service = RunService(Settings.load(), recover=False)
    try:
        yield service
    finally:
        service.close()


def write_catalog(tmp_path: Path, data: dict | None = None) -> Path:
    path = tmp_path / "tasks.json"
    path.write_text(json.dumps(data or CATALOG), encoding="utf-8")
    return path


# ---------- the template ----------

def test_the_template_is_a_task_file_the_adapter_accepts(tmp_path):
    """One template has to load under every mode as it stands."""
    adapter = TaskCatalogAdapter(Path(tmp_path))
    for mode in TEMPLATE_MODES:
        data = json.loads(json.dumps(default_template()))
        data["mode"] = mode
        path = tmp_path / f"template-{mode}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        catalog = adapter.load(path)
        assert catalog.mode == mode
        assert len(catalog.tasks) == 1


def test_the_template_carries_the_fields_of_every_mode():
    task = default_template()["tasks"][0]
    for fields in MODE_REQUIREMENTS.values():
        for field in fields:
            assert field in task


def test_the_file_in_the_repository_is_the_template():
    """The file the console hands out and the one in the repository are one."""
    path = Path(__file__).resolve().parents[2] / "config" / "task_template.json"
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk == default_template()
    assert on_disk == template()


# ---------- import ----------

def test_importing_a_file_registers_every_task(service, tmp_path):
    result = TaskRegistry(service).import_catalog(path=str(write_catalog(tmp_path)))
    assert result["registered"] == 2 and result["failed"] == 0
    registered = {task["challenge_id"] for task in service.list_tasks()}
    assert registered == {"alpha", "beta"}


def test_importing_the_same_file_twice_does_not_duplicate(service, tmp_path):
    registry = TaskRegistry(service)
    path = str(write_catalog(tmp_path))
    first = registry.import_catalog(path=path)
    second = registry.import_catalog(path=path)
    assert [t["task_id"] for t in first["tasks"]] == [t["task_id"] for t in second["tasks"]]
    assert len(service.list_tasks()) == 2


def test_an_uploaded_file_is_kept_and_registered(service, tmp_path):
    result = TaskRegistry(service).import_catalog(
        content=json.dumps(CATALOG), filename="uploaded tasks.json")
    assert result["registered"] == 2
    kept = Path(result["catalog_path"])
    assert kept.is_file() and kept.name == "uploaded-tasks.json"
    assert kept.parent == service.settings.runtime_root / "task_imports"


def test_a_file_that_is_not_json_is_refused(service):
    with pytest.raises(InvalidArgument, match="not valid JSON"):
        TaskRegistry(service).import_catalog(content="{oops")


def test_a_task_file_that_breaks_the_rules_is_refused(service, tmp_path):
    path = write_catalog(tmp_path, {"version": 1, "mode": "natas", "tasks": [
        {"id": "alpha", "url": "http://alpha.example/"}]})
    with pytest.raises(InvalidArgument, match="requires url"):
        TaskRegistry(service).import_catalog(path=str(path))


# ---------- create ----------

def test_creating_one_task_from_a_file(service, tmp_path):
    task = TaskRegistry(service).create("catalog", str(write_catalog(tmp_path)), "alpha")
    assert task["challenge_id"] == "alpha"
    assert len(service.list_tasks()) == 1


def test_creating_a_task_that_is_not_in_the_file_is_refused(service, tmp_path):
    with pytest.raises(NotFound, match="not in"):
        TaskRegistry(service).create("catalog", str(write_catalog(tmp_path)), "gamma")


# ---------- delete ----------

def test_a_task_can_be_deleted(service, tmp_path):
    registry = TaskRegistry(service)
    registry.import_catalog(path=str(write_catalog(tmp_path)))
    task = service.list_tasks()[0]
    result = registry.delete(task["task_id"])
    assert result["detached_runs"] == 0
    assert [t["challenge_id"] for t in service.list_tasks()] == ["beta"]


def test_a_task_that_runs_still_use_is_not_deleted_silently(service, tmp_path):
    registry = TaskRegistry(service)
    registry.import_catalog(path=str(write_catalog(tmp_path)))
    task = service.list_tasks()[0]
    store = service.store()
    store.begin_run("R-1", task["task_id"], {"effective_config": {}}, "alpha",
                    "mock", store.origin)
    with pytest.raises(InvalidArgument, match="still use this task"):
        registry.delete(task["task_id"])
    # The force path detaches the run and removes the task.
    result = registry.delete(task["task_id"], force=True)
    assert result["detached_runs"] == 1
    assert [t["challenge_id"] for t in service.list_tasks()] == ["beta"]
    assert store.get_run("R-1")["task_id"] is None


def test_deleting_a_task_that_is_not_there_is_refused(service):
    with pytest.raises(NotFound, match="not found"):
        TaskRegistry(service).delete("T-does-not-exist")


def test_a_run_carries_the_name_of_its_task(service, tmp_path):
    """The run list shows the name of the task, not its id."""
    TaskRegistry(service).import_catalog(path=str(write_catalog(tmp_path)))
    task = service.list_tasks()[0]
    store = service.store()
    store.begin_run("R-1", task["task_id"], {"effective_config": {}}, "alpha",
                    "mock", store.origin)
    snapshot = service.snapshot("R-1")
    assert snapshot["task_title"] == task["title"]
    assert snapshot["task_title"] != task["task_id"]
