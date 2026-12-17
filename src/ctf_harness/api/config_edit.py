"""Editing the configuration files from the console.

The configuration is hand-written YAML whose comments explain the numbers. Two
rules follow:

* only the fields listed here can be changed - a typo in a path must not be
  able to write anything else;
* the file is rewritten with a round-trip loader, so the comments, the key order
  and the layout survive; the result is parsed again and compared before it
  replaces the original, and the previous content is kept as a backup.
"""
from __future__ import annotations

import io
import os
import shutil
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

#: file -> {"kind": model | budget | global, "fields": {field path: type}}.
#: `model` and `budget` apply to every profile of the file's section; `global`
#: applies to the file itself and its field paths are dotted.
EDITABLE: dict[str, dict[str, Any]] = {
    "config/models.yaml": {
        "kind": "model",
        "section": "models",
        "fields": {
            "model_id": "str",
            "model_env": "str",
            "api_key_env": "str",
            "base_url": "str",
            "requires_key": "bool",
            "thinking_default": "bool",
            "context.max_model_len": "int",
            "context.max_output_tokens": "int",
            "context.max_output_tokens_thinking": "int",
        },
    },
    "config/policy.yaml": {
        "kind": "budget",
        "section": "budget_profiles",
        "fields": {
            "max_steps": "int",
            "max_tokens": "int",
            "max_tool_calls": "int",
            "max_wall_time_s": "int",
            "no_progress_feedback_after": "int",
            "max_flag_rejections": "int",
            "max_format_rejections": "int",
        },
        # Fields of the file itself, next to the budget profiles.
        "global_fields": {
            "task_queue.enabled": "bool",
            "task_queue.max_tasks": "int",
            "task_queue.stop_on_failure": "bool",
            "task_queue.timeout_per_task_s": "int",
        },
    },
    "config/console.yaml": {
        "kind": "global",
        "section": "",
        "fields": {
            "api.host": "str",
            "api.port": "int",
            "sse.poll_interval_s": "int",
            "sse.heartbeat_s": "int",
            "pagination.default_page_size": "int",
            "pagination.max_page_size": "int",
        },
    },
}

_INT_MAX = 10_000_000
_STR_MAX = 2000

LABELS = {
    "model_id": "模型 id",
    "model_env": "模型 id 的环境变量",
    "api_key_env": "密钥的环境变量",
    "base_url": "服务地址",
    "requires_key": "需要密钥",
    "thinking_default": "默认开启 thinking",
    "context.max_model_len": "上下文长度",
    "context.max_output_tokens": "输出上限（普通）",
    "context.max_output_tokens_thinking": "输出上限（thinking）",
    "max_steps": "轮次",
    "max_tokens": "Token 预算",
    "max_tool_calls": "工具调用预算",
    "max_wall_time_s": "时限（秒）",
    "no_progress_feedback_after": "无进展提示阈值",
    "max_flag_rejections": "拒答上限",
    "max_format_rejections": "格式拒答上限",
    "api.host": "监听地址",
    "api.port": "监听端口",
    "sse.poll_interval_s": "SSE 轮询间隔",
    "sse.heartbeat_s": "SSE 心跳间隔",
    "pagination.default_page_size": "默认分页",
    "pagination.max_page_size": "最大分页",
    "task_queue.enabled": "启用连续执行",
    "task_queue.max_tasks": "单次最多任务数",
    "task_queue.stop_on_failure": "失败后停止",
    "task_queue.timeout_per_task_s": "单任务时限（秒）",
}

KIND_LABELS = {"model": "模型档案", "budget": "预算档案", "global": "全局"}


class ConfigEditError(ValueError):
    """A change that must not be written."""


def _yaml() -> YAML:
    yaml = YAML()
    yaml.preserve_quotes = True
    yaml.width = 4096          # a long URL must not be folded into two lines
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.default_flow_style = False
    # `null` stays `null`: the default representation writes an empty value,
    # which would rewrite every unset field in the file.
    yaml.representer.add_representer(
        type(None),
        lambda self, data: self.represent_scalar("tag:yaml.org,2002:null", "null"),
    )
    return yaml


def _dump(data: Any) -> str:
    buffer = io.StringIO()
    _yaml().dump(data, buffer)
    return buffer.getvalue()


def _get(data: Any, path: str) -> Any:
    node: Any = data
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            raise ConfigEditError(f"unknown path: {path}")
        node = node[part]
    return node


def _set(data: Any, path: str, value: Any) -> None:
    parts = path.split(".")
    node: Any = data
    for part in parts[:-1]:
        if not isinstance(node, dict) or part not in node:
            raise ConfigEditError(f"unknown path: {path}")
        node = node[part]
    if not isinstance(node, dict) or parts[-1] not in node:
        raise ConfigEditError(f"unknown path: {path}")
    node[parts[-1]] = value


def _field_type(declared: str, value: Any) -> str:
    """The type of the value the file actually holds.

    The declared type is only a fallback for a field that has no value yet:
    a file the operator edited by hand (a float where the table says an
    integer, say) keeps the type it really has, so the console never asks
    for a value the field cannot hold.
    """
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    return declared


def _typed(kind: str, raw: Any) -> Any:
    """The value as the field's type, or an error."""
    if kind == "int":
        if isinstance(raw, bool) or not isinstance(raw, (int, str)):
            raise ConfigEditError("expected an integer")
        try:
            value = int(str(raw).strip())
        except ValueError:
            raise ConfigEditError(f"expected an integer, got {raw!r}") from None
        if value < 0 or value > _INT_MAX:
            raise ConfigEditError(f"the value must be between 0 and {_INT_MAX}")
        return value
    if kind == "float":
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            raise ConfigEditError("expected a number")
        try:
            value = float(str(raw).strip())
        except ValueError:
            raise ConfigEditError(f"expected a number, got {raw!r}") from None
        if value != value or value in (float("inf"), float("-inf")):
            raise ConfigEditError("expected a finite number")
        return value
    if kind == "bool":
        if isinstance(raw, bool):
            return raw
        text = str(raw).strip().lower()
        if text in ("true", "1", "yes", "on"):
            return True
        if text in ("false", "0", "no", "off"):
            return False
        raise ConfigEditError(f"expected a boolean, got {raw!r}")
    text = "" if raw is None else str(raw)
    if len(text) > _STR_MAX or "\n" in text:
        raise ConfigEditError("the value is too long or contains a newline")
    return text


def _split(file: str, path: str) -> tuple[str, str, str]:
    """(profile, field path, kind) for one requested path."""
    spec = EDITABLE.get(file)
    if spec is None:
        raise ConfigEditError(f"this file is not editable: {file}")
    fields: dict[str, str] = spec["fields"]
    kind = str(spec["kind"])
    file_fields: dict[str, str] = spec.get("global_fields") or {}
    if path in file_fields:
        return "", path, file_fields[path]
    if kind == "global":
        if path not in fields:
            raise ConfigEditError(f"unknown field: {path} in {file}")
        return "", path, fields[path]
    profile, _, rest = path.partition(".")
    if not profile or rest not in fields:
        raise ConfigEditError(f"unknown path: {path} in {file}")
    return profile, rest, fields[rest]


def overview(project_root: Path) -> dict[str, Any]:
    """Every editable field with its current value, grouped for display."""
    out: dict[str, Any] = {}
    for file, spec in EDITABLE.items():
        data = _yaml().load((project_root / file).read_text(encoding="utf-8"))
        kind = str(spec["kind"])
        fields: dict[str, str] = spec["fields"]
        section = str(spec.get("section") or "")
        groups: list[dict[str, Any]] = []
        if kind == "global":
            items = []
            for field, ftype in fields.items():
                try:
                    value = _get(data, field)
                except ConfigEditError:
                    continue
                items.append({"path": field, "field": field, "label": LABELS.get(field, field),
                              "type": _field_type(ftype, value), "value": value})
            groups.append({"name": "global", "label": KIND_LABELS["global"], "fields": items})
        else:
            for name in sorted((data.get(section) or {}).keys()):
                items = []
                for field, ftype in fields.items():
                    try:
                        value = _get(data[section][name], field)
                    except ConfigEditError:
                        continue
                    items.append({"path": f"{name}.{field}", "field": field,
                                  "label": LABELS.get(field, field),
                                  "type": _field_type(ftype, value), "value": value})
                if items:
                    groups.append({"name": name, "label": f"{KIND_LABELS[kind]} {name}",
                                   "fields": items})
        file_items = []
        for field, ftype in (spec.get("global_fields") or {}).items():
            try:
                value = _get(data, field)
            except ConfigEditError:
                continue
            file_items.append({"path": field, "field": field,
                               "label": LABELS.get(field, field),
                               "type": _field_type(ftype, value), "value": value})
        if file_items:
            groups.append({"name": "global", "label": KIND_LABELS["global"], "fields": file_items})
        out[file] = {"groups": groups}
    return out


def patch(project_root: Path, file: str, path: str, raw: Any) -> dict[str, Any]:
    """Change one field and write the file back.

    The file is parsed, changed, dumped, parsed again and compared before it
    replaces the original: a change that would alter anything else is refused.
    """
    if file not in EDITABLE:
        raise ConfigEditError(f"this file is not editable: {file}")
    target = project_root / file
    if not target.is_file():
        raise ConfigEditError(f"no such configuration file: {file}")
    profile, field, declared = _split(file, path)

    text = target.read_text(encoding="utf-8")
    data = _yaml().load(text)
    spec = EDITABLE[file]
    section = str(spec.get("section") or "")
    if profile:
        if section not in (data or {}) or profile not in data[section]:
            raise ConfigEditError(f"unknown profile: {profile} in {file}")
        container = data[section][profile]
    else:
        container = data
    try:
        current = _get(container, field)
    except ConfigEditError:
        raise ConfigEditError(f"unknown path: {path}") from None
    # The value has to fit the field that is there, not the one the table
    # expects: a float stays a float and an integer stays an integer.
    value = _typed(_field_type(declared, current), raw)
    if current == value:
        return {"file": file, "path": path, "value": value, "changed": False}
    _set(container, field, value)

    rendered = _dump(data)
    # The result has to parse and has to say exactly what was asked for.
    check = _yaml().load(rendered)
    try:
        verify = _get(check[section][profile], field) if profile else _get(check, field)
    except ConfigEditError:
        raise ConfigEditError("the change would not survive a round trip") from None
    if verify != value:
        raise ConfigEditError("the change would not survive a round trip")

    backup = project_root / "var" / "runtime" / "config_backup"
    backup.mkdir(parents=True, exist_ok=True)
    shutil.copy2(target, backup / target.name)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(rendered, encoding="utf-8")
    os.replace(tmp, target)
    return {"file": file, "path": path, "value": value, "changed": True}
