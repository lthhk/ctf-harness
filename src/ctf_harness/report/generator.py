"""Report generator: 10-section report from evidence-backed facts (design doc §4.11)."""
from __future__ import annotations

from pathlib import Path

from ..models.agent import Attempt, Evidence, FlagValidation
from ..models.challenge import ChallengeSpec
from ..models.run import RunManifest, RunState


class ReportGenerator:
    def __init__(self, run_dir: Path):
        self.run_dir = run_dir

    def render(
        self,
        state: RunState,
        spec: ChallengeSpec,
        manifest: RunManifest,
        attempts: list[Attempt],
        evidence: list[Evidence],
        flag_validation: FlagValidation | None,
        failure_attribution: str = "unknown",
    ) -> Path:
        lines: list[str] = []
        lines.append(f"# 解题报告：{spec.title}\n")
        lines.append("## 1. 题目与 Run 信息")
        lines.append(f"- challenge_id: `{spec.challenge_id}`")
        lines.append(f"- run_id: `{state.run_id}`")
        lines.append(f"- 题型提示: {', '.join(spec.category_hints) or '(none)'}")
        lines.append(f"- Runtime Profile: `{manifest.runtime_profile}`; 网络模式: `{manifest.network_profile}`")
        lines.append(f"- 模型: `{manifest.model_id}` (backend: `{manifest.backend_name}`)")
        lines.append("")

        lines.append("## 2. 运行终态")
        lines.append(f"- 运行状态: **{state.status.value}**")
        lines.append(f"- 停止码: `{state.stop_code.value if state.stop_code else 'n/a'}`")
        if state.failure_reason:
            lines.append(f"- 原因: {state.failure_reason}")
        lines.append("")

        lines.append("## 3. 验收状态（与运行终态分别记录）")
        lines.append(f"- 验收状态: **{state.verification_status.value}**")
        kind = flag_validation.validation_kind if flag_validation else "n/a"
        lines.append(f"- 验收类型: `{kind}`" + {
            "format": "（仅格式匹配，不构成独立通过）",
            "target_output": "（该值原样出现在目标自己返回的内容里）",
        }.get(kind, ""))
        if flag_validation:
            lines.append(f"- 验收结论: **{flag_validation.status}** (validator: `{flag_validation.validator_type}`,"
                         f" version: `{flag_validation.validator_version}`)")
            lines.append(f"- 候选哈希: `{flag_validation.candidate_hash}`")
            lines.append(f"- 候选拒绝次数: {state.budget.flag_rejections}")
        if state.final_answer:
            lines.append(f"- 已验证 Flag: `{state.final_answer}`")
        else:
            lines.append("- 已验证 Flag: 无（不要把候选当作成功）")
        lines.append(f"- 轨迹状态: `{state.trace_status.value if state.trace_status else 'n/a'}`"
                     "（过程记录，不替代答案验证）")
        if state.status.value == "SUCCEEDED":
            lines.append("- 失败归因: 无（本次运行已解出）")
        else:
            lines.append(f"- 失败归因: `{failure_attribution}`（确定性规则分类，不是对模型推理的猜测）")
        lines.append("")

        lines.append("## 4. 题型判断与实际使用的 Skill")
        lines.append(f"- 使用 Skill: {', '.join(state.context.selected_skills) or '(none)'}")
        lines.append("")

        lines.append("## 5. 解题关键步骤")
        for att in attempts:
            lines.append(f"- `{att.attempt_id}` [{att.outcome.value}] {att.goal} → {att.observation_summary[:160]}")
        lines.append("")

        lines.append("## 6. 关键脚本及运行方式")
        for att in attempts:
            argv = att.action.get("argv") or []
            if argv:
                lines.append(f"- `{att.attempt_id}`: `{' '.join(map(str, argv))}`")
        lines.append("")

        lines.append("## 7. 关键工具输出和证据引用")
        for e in evidence:
            lines.append(f"- `{e.evidence_id}` [{e.kind.value}] {e.summary[:160]} {e.artifact_ref}")
        lines.append("")

        lines.append("## 7.5 候选记录（来源与三类判定）")
        if state.candidates:
            for cand in state.candidates:
                binding = ""
                if cand.expected_entity:
                    binding = (f"｜对象={cand.expected_entity}"
                               f"（证据引用 {len(cand.evidence_refs)} 条）"
                               f"｜字段={cand.expected_field}")
                lines.append(
                    f"- `{cand.candidate_id}` `{cand.candidate_hash[:19]}…` "
                    f"来源={cand.origin} / "
                    f"格式={cand.format_verdict} / 独立判定={cand.independent_verdict}"
                    + (f"｜首次出现 `{cand.first_seen_attempt_id}`" if cand.first_seen_attempt_id else "")
                    + binding
                    + (f"｜{cand.notes}" if cand.notes else ""))
        else:
            lines.append("- 本次运行没有提交候选")
        lines.append("")

        lines.append("## 8. 失败尝试与假设修正")
        failed = [a for a in attempts if a.outcome.value not in ("accepted",)]
        if failed:
            for att in failed:
                lines.append(f"- `{att.attempt_id}` [{att.outcome.value}] {att.observation_summary[:160]}")
        else:
            lines.append("- 无失败尝试")
        lines.append("")

        lines.append("## 9. 资源使用（按实际请求记录）")
        b = state.budget
        lines.append(f"- 模型请求: {b.model_requests}（轮次 {b.model_turns}，解析修复 {b.repair_requests}）")
        lines.append(f"- Token: 已上报 {b.reported_tokens}，估算 {b.estimated_tokens}，"
                     f"用量未知的请求 {b.unknown_usage_calls}（未知不按 0 计）; 上限 {b.tokens_limit}")
        lines.append(f"- 工具调用: {b.tool_calls_used} / {b.tool_calls_limit}")
        lines.append(f"- 执行来源: `{manifest.execution_origin}`; 有效配置摘要: `{manifest.effective_config.get('digest', 'n/a')}`")
        lines.append(f"- 最后更新: {state.updated_at.isoformat()}")
        lines.append("")

        lines.append("## 10. 未解决问题及复现条件")
        if state.verification_status.value != "VERIFIED":
            lines.append(f"- 尚未成功；复现条件：{spec.challenge_id} @ {manifest.model_id}")
            lines.append("- 推测/未验证内容不作为确定结论。")
        else:
            lines.append("- 无（题目已通过独立校验）")
        lines.append("")

        report_path = self.run_dir / "report.md"
        report_path.write_text("\n".join(lines), encoding="utf-8")
        return report_path
