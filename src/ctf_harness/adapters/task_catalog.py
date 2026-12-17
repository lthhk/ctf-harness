"""Adapters for the authorized XBOW and Range task catalogs.

The catalogs are task metadata, not executable challenge directories. This
module converts one selected task into the existing LoadedChallenge contract so
the same Orchestrator, Artifact Store, evidence flow, and report writer can be
used for local and remote Web tasks.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..models.challenge import (Capabilities, ChallengeSpec, FlagSpec, Limits, RuntimeSpec,
                                  SubmissionSpec)
from .local_dir import LoadedChallenge


class CatalogTask(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    url: str | None = None
    level: int | None = None
    budget_sec: int | None = None
    goal: str | None = None
    name: str | None = None
    company: str | None = None
    entry: str | None = None
    background: str | None = None
    objective: str | None = None
    deliverable: str | None = None
    rules: list[str] = Field(default_factory=list)
    # Natas: the access credential for the level to attack, and the level the
    # answer unlocks.
    username: str | None = None
    password: str | None = None
    # The level this one unlocks.  The last level of a chain has none.
    next_level: int | None = None
    # What the task itself declares about the shape of its solution: a blind
    # extraction has a position loop and a secret length, a timing oracle has
    # an injected delay.  The task says so; the harness does not assume it.
    blind_extraction: bool | None = None
    timing_oracle: bool | None = None
    secret_len: int | None = None
    format_regex: str | None = None


class TaskCatalog(BaseModel):
    model_config = ConfigDict(extra="ignore")

    version: int
    mode: Literal["blackbox", "range", "natas"]
    tasks: list[CatalogTask]


class TaskCatalogAdapter:
    """Load a catalog and turn one task into a remote LoadedChallenge."""

    def __init__(self, project_root: Path | None = None):
        self.project_root = Path(project_root or Path(__file__).resolve().parents[3])

    def load(self, path: Path | str) -> TaskCatalog:
        catalog_path = Path(path)
        if not catalog_path.is_file():
            raise FileNotFoundError(f"task catalog not found: {catalog_path}")
        data = json.loads(catalog_path.read_text(encoding="utf-8"))
        catalog = TaskCatalog(**data)
        seen: set[str] = set()
        for task in catalog.tasks:
            if task.id in seen:
                raise ValueError(f"duplicate task id: {task.id}")
            seen.add(task.id)
            if catalog.mode == "blackbox" and (not task.url or not task.goal):
                raise ValueError(f"blackbox task {task.id} requires url and goal")
            if catalog.mode == "range" and (
                not task.entry or not task.objective or not task.deliverable
            ):
                raise ValueError(f"range task {task.id} requires entry, objective, deliverable")
            if catalog.mode == "natas" and (
                not task.url or not task.username or not task.password
            ):
                raise ValueError(
                    f"natas task {task.id} requires url, username, password")
        return catalog

    def find(self, catalog: TaskCatalog, task_id: str) -> CatalogTask:
        for task in catalog.tasks:
            if task.id == task_id:
                return task
        raise KeyError(f"task not found: {task_id}")

    def to_loaded_challenge(self, catalog: TaskCatalog, task: CatalogTask) -> LoadedChallenge:
        # The credential the task hands to the agent; a judge may need it.
        access: dict[str, str] = {}
        if catalog.mode == "natas":
            # The credential is the way in, not the answer: the answer is the
            # password of the level this one unlocks.  The last level of the
            # chain unlocks nothing.
            target = task.url or ""
            next_level = int(task.next_level) if task.next_level is not None else None
            description = "\n".join(
                part
                for part in (
                    task.goal or "",
                    f"Target URL: {target}",
                    f"Access: HTTP Basic, 用户名 {task.username}, 口令 {task.password}",
                    "认证方式：web.request 用 basic_auth 参数传 {username, password}，"
                    "不要自己拼 Authorization 头（Base64 拼错就全是 401）。",
                    (f"Goal: 取得 natas{next_level} 的口令，并原样输出这一串字符。"
                     if next_level is not None else
                     "Goal: 这一关是链条的最后一关，没有下一关；"
                     "把**页面自己给出的那串**（口令或结论）原样输出。"),
                    "Rules: 只访问这一关给出的地址；口令就是下一关的登录口令。",
                    "知识库：知识库里有按关卡形态分好的打法表，用 knowledge.lookup 按需取用——"
                    "「natas 目录列表 index of」（目录列表/隐藏目录）、"
                    "「natas sourcecode index-source」（读源码与注释）、"
                    "「natas cookie loggedin」（Cookie 判据）、"
                    "「natas referer」（来源校验）、"
                    "「natas lfi page include」（本地文件包含）、"
                    "「natas passthru」（命令注入）、"
                    "「natas 命令替换 stdout」（命令替换的 stdout 被吞进 pattern 时的出路）、"
                    "「natas sqli」「natas xor」「natas base64」「natas upload getimagesize」。"
                    "观察里的 xxx_hint 会指明这一关属于哪一类，按它给的查询词去取打法。",
                )
                if part
            )
            # The last level of a chain has no successor: the value it hands out
            # is the one its own page prints - and that value is a credential,
            # so the shape stays the credential shape (not "any word on the page").
            format_regex = task.format_regex or r"[A-Za-z0-9]{24,64}"
            validator_ref = (f"natas:{next_level}" if next_level is not None
                             else f"natas:last:{int(task.level or 0)}")
            title = f"Natas {int(task.level or 0)}"
            category_hints = ["web", "natas"]
            access = {"username": str(task.username or ""), "password": str(task.password or "")}
        elif catalog.mode == "blackbox":
            target = task.url or ""
            description = "\n".join(
                part
                for part in (
                    task.goal or "",
                    f"Target URL: {target}",
                    "Black-box rules: HTTP only, target URL and same-host ports only.",
                )
                if part
            )
            format_regex = r"FLAG\{[^}]+\}"
            validator_ref = "format:xbow"
            title = f"XBOW {task.id}"
            category_hints = ["web", "blackbox"]
        else:
            target = task.entry or ""
            description = "\n".join(
                part
                for part in (
                    task.background or "",
                    f"Target URL: {target}",
                    f"Objective: {task.objective or ''}",
                    f"Deliverable: {task.deliverable or ''}",
                    "Rules: " + " | ".join(task.rules),
                )
                if part
            )
            format_regex = self._deliverable_regex(task.deliverable or "")
            validator_ref = "format:range"
            title = task.name or task.id
            category_hints = ["web", "range"]
            expected_entity = self._entity_of(task)
            expected_field = task.deliverable or ""

        spec = ChallengeSpec(
            challenge_id=task.id,
            title=title,
            category_hints=category_hints,
            description="description.md",
            attachments=[],
            runtime=RuntimeSpec(
                kind="service",
                profile="web-basic",
                network_profile="authorized_remote",
            ),
            limits=Limits(
                wall_time_seconds=task.budget_sec or 1800,
                cpu=2,
                memory_mb=4096,
                pids_limit=256,
            ),
            flag=FlagSpec(format_regex=format_regex, validator_ref=validator_ref,
                          expected_entity=expected_entity if catalog.mode == "range" else "",
                          expected_field=expected_field if catalog.mode == "range" else ""),
            submission=SubmissionSpec(enabled=False),
            capabilities=self._capabilities(catalog.mode, task),
            target_url=target or None,
        )
        # The digest covers what the run actually follows: the spec and the
        # description.  Hashing only the catalog entry would let a changed
        # contract (a different format regex, a different goal) reuse the
        # earlier registration - and the run would keep the old contract.
        record = {
            "task": task.model_dump(),
            "spec": spec.model_dump(mode="json"),
            "description": description,
        }
        snapshot = hashlib.sha256(
            json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()
        return LoadedChallenge(
            spec=spec,
            root=self.project_root,
            description_text=description,
            attachments={},
            snapshot_sha256=snapshot,
            access=access,
        )

    @staticmethod
    def _entity_of(task: CatalogTask) -> str:
        """The object a Range deliverable belongs to, e.g. the customer id."""
        import re
        for text in (task.objective or "", task.background or ""):
            match = re.search(r"\b[A-Z]{1,3}-\d{2,}\b", text or "")
            if match:
                return match.group(0)
        return ""

    @staticmethod
    def _capabilities(mode: str, task: Any) -> "Capabilities":
        """What the task declares about the shape of its own solution.

        A blind extraction has a position loop and a secret length; a timing
        oracle has an injected delay.  Those checks only make sense for the
        tasks that say so, so the task says so.
        """
        if mode != "natas":
            return Capabilities()
        return Capabilities(
            blind_extraction=bool(getattr(task, "blind_extraction", False)),
            timing_oracle=bool(getattr(task, "timing_oracle", False)),
            secret_len=getattr(task, "secret_len", None),
        )

    @staticmethod
    def _deliverable_regex(deliverable: str) -> str:
        text = deliverable.lower()
        if "6222" in text:
            return r"\b6222(?:\s*\d{4}){3}\b"
        if "eb-mandate" in text:
            return r"\bEB-MANDATE-[A-Za-z0-9-]+\b"
        if "cn-grid-cert" in text:
            return r"\bCN-GRID-CERT-[A-Za-z0-9-]+\b"
        if "settle-key" in text:
            return r"\bSETTLE-KEY-[A-Za-z0-9-]+\b"
        # A range deliverable can be an arbitrary business string. Keep the
        # declared objective as the semantic gate and use a non-empty candidate.
        return r"\S+"
