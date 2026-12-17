"""Creating, importing and deleting tasks.

A task file is the JSON catalog the CLI already reads: a version, a mode and a
list of tasks.  The template below is the file a user fills in; importing it
registers every task of the file in one go.  The registration is idempotent -
the same file imported twice yields the same tasks, not twice as many.

The rules are the ones of the catalog adapter, not new ones: a task file has
to say which mode it belongs to and every task of that mode has to carry the
fields that mode needs.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..adapters.task_catalog import TaskCatalogAdapter
from .run_service import InvalidArgument, NotFound, RunService

#: The modes a task file may use.  Each one has its own required fields.
TEMPLATE_MODES = ("natas", "blackbox", "range")

#: Every field a task of any mode can carry, with a placeholder value.
#: One template holds all of them: the `mode` of the file says which ones are
#: required, so the same file works for every kind of task.
_UNION_FIELDS: tuple[tuple[str, Any, str], ...] = (
    ("id", "task-1", "题目 id，文件内唯一"),
    ("name", "任务名", "题目名称（range 用）"),
    ("level", 0, "关卡序号（natas 用）"),
    ("url", "http://target.example/", "入口地址（natas / blackbox 用）"),
    ("username", "user", "入口用户名（natas 用）"),
    ("password", "password", "入口口令（natas 用）"),
    ("next_level", 1, "答案解锁的下一关（natas 用）"),
    ("entry", "http://target.example/", "入口地址（range 用）"),
    ("background", "背景说明", "背景（range 用）"),
    ("objective", "要达成什么", "目标（range 用）"),
    ("deliverable", "交付物字段名", "交付物（range 用）"),
    ("rules", ["只访问清单给出的目标地址"], "规则（range 用）"),
    ("budget_sec", 1800, "时限（秒）"),
    ("goal", "取得下一关的口令并原样输出", "目标（natas / blackbox 用）"),
)

#: The rules of each mode: what a task of that mode has to carry.
MODE_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    "natas": ("url", "username", "password", "next_level"),
    "blackbox": ("url", "goal"),
    "range": ("entry", "objective", "deliverable"),
}

#: The file the console hands out. It can be edited; the console serves it.
TEMPLATE_FILE = Path("config") / "task_template.json"

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def default_template() -> dict[str, Any]:
    """The task file a user fills in.

    Every field of every mode is present with a placeholder, so the file is
    valid under each mode as it stands - the values are what the user
    replaces, and the `mode` of the file says which fields are required.
    """
    task: dict[str, Any] = {}
    for name, placeholder, comment in _UNION_FIELDS:
        task[name] = placeholder
        task[f"_{name}"] = comment
    return {
        "version": 1,
        "mode": "natas",
        "rules": {
            "allow": ["仅访问清单给出的目标地址"],
            "deny": ["访问未授权的主机"],
            "output": "transcript 中出现交付物即判解出",
        },
        "tasks": [task],
        "_note": "以 _ 开头的键是给人看的说明，导入时忽略；每个任务一条。"
                 "文件里的 mode 决定哪些字段必填："
                 + "；".join(f"{mode} 需要 {', '.join(fields)}"
                             for mode, fields in MODE_REQUIREMENTS.items())
                 + "。其余字段填了也不会出错。",
    }


def template() -> dict[str, Any]:
    """The task file the console hands out.

    The file in the repository is the template; editing it changes what the
    operator gets.  A file that cannot be read falls back to the built-in one
    rather than failing the page.
    """
    path = Path(__file__).resolve().parents[3] / TEMPLATE_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default_template()
    if not isinstance(data, dict) or "tasks" not in data:
        return default_template()
    return data


class TaskRegistry:
    """The task list of one console: create, import, delete."""

    def __init__(self, service: RunService):
        self.service = service

    # ---------- template ----------
    def template(self) -> dict[str, Any]:
        return template()

    # ---------- import ----------
    def import_catalog(self, path: str | None = None, content: str | None = None,
                       filename: str | None = None) -> dict[str, Any]:
        """Register every task of a task file.

        The file is either on disk (`path`) or uploaded from the browser
        (`content`).  An uploaded file is kept under `var/runtime/task_imports`
        so that the registration can point at a real file, the way a catalog
        that was already on disk does.
        """
        if not path and not content:
            raise InvalidArgument("a task file is needed: give its path or its content")
        if content is not None:
            catalog_path = self._store_upload(content, filename)
        else:
            catalog_path = self._resolve_path(path or "")
        adapter = TaskCatalogAdapter(self.service.settings.project_root)
        try:
            catalog = adapter.load(catalog_path)
        except (OSError, ValueError) as exc:
            raise InvalidArgument(str(exc)) from None
        results: list[dict[str, Any]] = []
        for task in catalog.tasks:
            try:
                registered = self.service.register_catalog_task(catalog_path, task.id)
                results.append({"challenge_id": task.id, "task_id": registered["task_id"],
                                "title": registered.get("title", ""), "error": ""})
            except Exception as exc:  # noqa: BLE001 - one bad task must not stop the file
                results.append({"challenge_id": task.id, "task_id": "", "title": "",
                                "error": f"{type(exc).__name__}: {exc}"[:300]})
        return {"catalog_path": str(catalog_path), "mode": catalog.mode,
                "tasks": results,
                "registered": sum(1 for item in results if item["task_id"]),
                "failed": sum(1 for item in results if item["error"])}

    def _store_upload(self, content: str, filename: str | None) -> Path:
        name = _SAFE_NAME.sub("-", Path(filename or "tasks.json").name).strip(".-") or "tasks.json"
        if not name.endswith(".json"):
            name += ".json"
        target_dir = self.service.settings.runtime_root / "task_imports"
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / name
        try:
            json.loads(content)
        except ValueError as exc:
            raise InvalidArgument(f"this file is not valid JSON: {exc}") from None
        target.write_text(content, encoding="utf-8")
        return target

    def _resolve_path(self, path: str) -> Path:
        root = self.service.settings.project_root
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            resolved = candidate.resolve()
        except OSError as exc:
            raise InvalidArgument(f"cannot read {path}: {exc}") from None
        if not resolved.is_file():
            raise NotFound(f"no such task file: {path}")
        return resolved

    # ---------- create ----------
    def create(self, source_kind: str, source_ref: str,
               challenge_id: str | None = None) -> dict[str, Any]:
        """Register one task, either from a task file or from a local directory."""
        kind = (source_kind or "catalog").strip()
        if kind == "catalog":
            catalog_path = self._resolve_path(source_ref)
            adapter = TaskCatalogAdapter(self.service.settings.project_root)
            try:
                catalog = adapter.load(catalog_path)
            except (OSError, ValueError) as exc:
                raise InvalidArgument(str(exc)) from None
            if not challenge_id:
                raise InvalidArgument("a catalog task needs the id of the task to register")
            try:
                adapter.find(catalog, challenge_id)
            except KeyError:
                raise NotFound(f"task {challenge_id} is not in {source_ref}") from None
            return self.service.register_catalog_task(catalog_path, challenge_id)
        if kind == "local_dir":
            directory = self._resolve_dir(source_ref)
            return self.service.register_task(directory)
        raise InvalidArgument(f"unknown source kind: {source_kind!r} "
                              "(known: catalog, local_dir)")

    def _resolve_dir(self, path: str) -> Path:
        root = self.service.settings.project_root
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = root / candidate
        resolved = candidate.resolve()
        if not resolved.is_dir():
            raise NotFound(f"no such directory: {path}")
        return resolved

    # ---------- delete ----------
    def delete(self, task_id: str, force: bool = False) -> dict[str, Any]:
        """Remove a task from the list.

        The runs that used it keep their record; `force` detaches them.
        """
        store = self.service.store()
        try:
            store.get_task(task_id)
        except Exception as exc:  # noqa: BLE001 - the store's own "not found"
            raise NotFound(f"task not found: {task_id}") from exc
        from ..storage.repository import TaskInUseError
        try:
            detached = store.delete_task(task_id, detach_runs=force)
        except TaskInUseError as exc:
            raise InvalidArgument(str(exc)) from None
        return {"task_id": task_id, "detached_runs": detached}
