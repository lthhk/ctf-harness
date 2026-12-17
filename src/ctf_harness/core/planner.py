"""Deterministic, bounded planning for small-model Agents."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..models.challenge import ChallengeSpec
from ..models.agent import AttemptOutcome


@dataclass
class PlanStep:
    name: str
    objective: str


@dataclass
class TaskPlan:
    """The ordered phases of one challenge.

    The run tracks which phase it is in itself (`state.context.plan_index`), so
    the plan carries no progress state of its own.
    """

    steps: list[PlanStep] = field(default_factory=list)


class Planner:
    def build(self, spec: ChallengeSpec) -> TaskPlan:
        """The plan shape for this challenge.

        It depends on the runtime kind only. An earlier signature took the recon
        facts and never read them, which suggested the plan reacted to evidence
        it does not look at.
        """
        if spec.runtime.kind == "service":
            steps = [
                PlanStep("recon", "读取首页、表单、链接和公开端点，确认入口与认证方式"),
                PlanStep("auth", "使用可见凭据或有界默认凭据完成认证，保持会话"),
                PlanStep("enumerate", "枚举登录后的功能、对象 ID、API 和输入点"),
                PlanStep("exploit", "针对已确认输入点执行最小化验证，取得交付物"),
                PlanStep("extract", "从响应或 Artifact 中提取候选并交给校验器"),
            ]
        else:
            steps = [
                PlanStep("recon", "识别附件类型、文件结构和可用工具"),
                PlanStep("analyze", "提取关键数据并形成可检验假设"),
                PlanStep("exploit", "编写/执行最小脚本验证假设"),
                PlanStep("extract", "恢复候选 Flag 并交给独立校验器"),
            ]
        return TaskPlan(steps=steps)

