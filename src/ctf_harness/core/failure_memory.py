"""Run diagnostics for repeated actions and failed observations (design doc §7.3).

A repeated action signature is not proof of a stall: the environment may have
changed between calls. This class records signatures and observation digests and
only offers a short hint when the *feedback* itself repeats. It never blocks an
action; the global budget alone decides when a run stops.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from ..models.agent import AttemptOutcome
from ..models.tool import ToolCall


@dataclass
class FailureMemory:
    max_repeats: int = 2
    counts: dict[str, int] = field(default_factory=dict)
    # Bounded per-signature digests of normalized observations, newest last.
    observations: dict[str, list[str]] = field(default_factory=dict)
    hints: list[str] = field(default_factory=list)
    invalid_actions: int = 0
    # How often each *error* has been seen, whatever action produced it.
    errors: dict[str, int] = field(default_factory=dict)

    def signature(self, action: ToolCall) -> str:
        payload = {"tool": action.tool_name, "arguments": action.arguments}
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def _digest(summary: str) -> str:
        normalized = re.sub(r"\s+", " ", summary.strip().lower())
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    @staticmethod
    def _error_signature(summary: str) -> str:
        """The error a run keeps hitting, in a form that ignores the noise.

        A script that dies with the same exception twice in a row is not
        making progress, and the model usually needs to be told to look at
        that line instead of running the same file again.
        """
        lines = [line.strip() for line in (summary or "").splitlines() if line.strip()]
        for line in reversed(lines):
            if re.match(r"^[A-Za-z_][\w.]*(Error|Exception)\b", line):
                return line[:200]
        for line in reversed(lines):
            if line.startswith("Traceback"):
                return line[:200]
        return ""

    def same_feedback_repeated(self, action: ToolCall) -> bool:
        """True when the last `max_repeats` observations of this action were identical."""
        digests = self.observations.get(self.signature(action), [])
        window = digests[-self.max_repeats:]
        return len(window) >= self.max_repeats and len(set(window)) == 1

    def record(self, action: ToolCall, outcome: AttemptOutcome | str, summary: str) -> str | None:
        """Record one action/observation pair; return a hint when one is warranted."""
        sig = self.signature(action)
        self.counts[sig] = self.counts.get(sig, 0) + 1
        digests = self.observations.setdefault(sig, [])
        digests.append(self._digest(summary))
        del digests[: max(0, len(digests) - self.max_repeats)]
        category = classify_failure(outcome, summary)
        if category == "invalid_action":
            self.invalid_actions += 1
        hint: str | None = recovery_hint(category, action, summary) or None
        if not hint and self.same_feedback_repeated(action):
            hint = (
                f"动作 {action.tool_name} 已连续 {self.max_repeats} 次得到完全相同的反馈；"
                "若反馈中没有新信息，请更换参数、方法或回到侦察。"
            )
        signature = self._error_signature(summary)
        if signature:
            self.errors[signature] = self.errors.get(signature, 0) + 1
            seen = self.errors[signature]
            if not hint and seen >= 2:
                hint = (
                    f"同一个报错已经出现 {seen} 次了：{signature}\n"
                    "先**定位那一行**（`workspace.read` 把出错的脚本读一遍，"
                    "打印出参与运算的值），再改；不要原样重跑同一个文件。"
                )
        if hint and hint not in self.hints:
            self.hints.append(hint)
            del self.hints[:-12]
        return hint

    def render(self) -> list[str]:
        return self.hints[-8:]


def classify_failure(outcome: AttemptOutcome | str, summary: str) -> str:
    value = outcome.value if isinstance(outcome, AttemptOutcome) else str(outcome)
    text = summary.lower()
    if value == AttemptOutcome.policy_denied.value:
        return "policy_denied"
    if value == "invalid_arguments" or ("invalid" in text and "url" in text):
        return "invalid_action"
    if "incorrect username or password" in text or "invalid credentials" in text or "登录失败" in text:
        return "login_failed"
    if re.search(r"http (401|403)", text):
        return "auth_required"
    if re.search(r"http 404|not found", text):
        return "not_found"
    if "timed out" in text or "timeout" in text:
        return "timeout"
    if "artifact" in text and "(empty)" in text:
        return "empty_artifact"
    if value in (AttemptOutcome.tool_misuse.value, AttemptOutcome.environment_issue.value):
        return value
    return ""


def recovery_hint(category: str, action: ToolCall, summary: str) -> str:
    if category == "login_failed":
        return "登录失败：不要重复同一组凭据；检查表单字段，尝试页面提示的其他默认账号，或转向认证绕过/其他入口。"
    if category == "auth_required":
        return "需要认证：先完成登录或携带会话 Cookie/Token，不要直接重复访问受保护端点。"
    if category == "not_found":
        return "端点不存在：停止盲猜路径，回到首页/OpenAPI/链接枚举，使用已发现的真实路由。"
    if category == "invalid_action":
        return "动作参数非法：按工具 JSON Schema 修正；URL 使用 percent-encoding，表单使用 data 字段。"
    if category == "empty_artifact":
        return "Artifact 为空：确认 artifact_ref 是否来自上一次响应，或改用关键词/行范围读取。"
    if category == "timeout":
        return "请求超时：缩小请求范围、降低超时或检查目标可达性，不要立即重复同一请求。"
    if category == "policy_denied":
        return "动作被策略拒绝：只访问授权目标和允许的工具，不尝试绕过 allowlist。"
    return ""
