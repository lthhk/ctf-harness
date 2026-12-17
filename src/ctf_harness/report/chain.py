"""What the chain actually did, read back from a run's own event log.

The claim "evidence first, hints second, memory written" is only worth anything
if a run can show it. This reads `chain.*` events and prints the per-turn table
plus the channel usage, so a prediction about the chain can be checked against
the run that produced it.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _load(events_path: Path) -> list[dict[str, Any]]:
    if not events_path.exists():
        return []
    out: list[dict[str, Any]] = []
    for line in events_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue  # a half-written last line is not a reason to fail
    return out


def build_report(run_dir: Path) -> str:
    events = _load(run_dir / "events.jsonl")
    if not events:
        return f"# 链路报告 {run_dir.name}\n\n没有事件日志。\n"

    observations = [e["data"] for e in events if e.get("event_type") == "chain.observation"]
    memory = [e["data"] for e in events if e.get("event_type") == "chain.memory"]
    projections = [e["data"] for e in events if e.get("event_type") == "chain.projection"]
    actions = [e["data"] for e in events if e.get("event_type") == "assistant.message"]

    lines: list[str] = [f"# 链路报告 {run_dir.name}", ""]
    lines.append(f"- 工具结果 {len(observations)} 次 / 模型请求 {len(projections)} 次 / 动作 {len(actions)} 次")
    if observations:
        ev = sum(int(o.get("evidence_chars", 0)) for o in observations)
        hint = sum(int(o.get("hint_chars", 0)) for o in observations)
        head = sum(int(o.get("header_chars", 0)) for o in observations)
        total = max(1, ev + hint + head)
        lines.append(
            f"- 观察预算分配：证据 {ev}（{ev * 100 // total}%）"
            f" / 提示 {hint}（{hint * 100 // total}%）"
            f" / 头部 {head}（{head * 100 // total}%）")
        keys: dict[str, int] = {}
        for o in observations:
            for key in o.get("hint_keys", []):
                keys[key] = keys.get(key, 0) + 1
        dropped: dict[str, int] = {}
        for o in observations:
            for key in o.get("hint_keys_dropped", []):
                dropped[key] = dropped.get(key, 0) + 1
        filtered: dict[str, int] = {}
        for o in observations:
            for key in o.get("hint_keys_filtered", []):
                filtered[key] = filtered.get(key, 0) + 1
        if keys:
            lines.append("- 出现的提示：" + "、".join(f"{k}×{v}" for k, v in sorted(keys.items())))
        if dropped:
            lines.append("- 因预算被丢弃（仍在 more_hints 里）："
                         + "、".join(f"{k}×{v}" for k, v in sorted(dropped.items())))
        if filtered:
            lines.append("- 因与本轮动作无关被过滤："
                         + "、".join(f"{k}×{v}" for k, v in sorted(filtered.items())))
    lines.append("")

    # Turns, in order, with what each of them actually did. The three streams
    # have different lengths - one observation per tool result, one memory per
    # turn, one action per model turn, and a finish turn emits its action before
    # any observation - so aligning them by index shifted every row after the
    # first finish.
    turns: list[dict[str, Any]] = []
    for event in events:
        if event.get("event_type") == "turn.started":
            data = event.get("data") or {}
            turns.append({"turn_id": str(data.get("turn_id") or ""),
                          "seq": int(event.get("seq") or 0),
                          "action": "", "observation": None, "memory": None})
    by_id = {turn["turn_id"]: turn for turn in turns if turn["turn_id"]}

    def _turn_at(seq: int) -> dict[str, Any] | None:
        """The turn that was open at `seq`."""
        found = None
        for turn in turns:
            if turn["seq"] <= seq:
                found = turn
            else:
                break
        return found

    for event in events:
        kind = event.get("event_type")
        data = event.get("data") or {}
        seq = int(event.get("seq") or 0)
        if kind == "assistant.message":
            turn = by_id.get(str(data.get("turn_id") or ""))
            if turn is not None:
                turn["action"] = str(data.get("preview", ""))[:48].replace("|", "\\|")
        elif kind == "chain.observation":
            turn = _turn_at(seq)
            if turn is not None:
                turn["observation"] = data
        elif kind == "chain.memory":
            turn = _turn_at(seq)
            if turn is not None:
                turn["memory"] = data

    lines.append("## 逐轮")
    lines.append("| # | 动作 | 证据/提示(字符) | 保留提示 | 记忆写入 |")
    lines.append("|---|------|------------------|----------|----------|")
    for i, turn in enumerate(turns, start=1):
        obs = turn["observation"] or {}
        mem = turn["memory"] or {}
        kept = ",".join(obs.get("hint_keys", [])) or "-"
        wrote = (f"obs={mem.get('recent_observations', 0)} "
                 f"q={mem.get('open_questions', 0)} "
                 f"fact={mem.get('verified_facts', 0)} "
                 f"pin={mem.get('pins', 0)} "
                 f"plan={mem.get('plan_index', 0)}") if mem else "-"
        evidence = (f"{obs.get('evidence_chars', 0)}/{obs.get('hint_chars', 0)}"
                    if obs else "-")
        lines.append(f"| {i} | {turn['action'] or '-'} | {evidence} | {kept} | {wrote} |")
    lines.append("")

    lines.append("## 通道使用")
    if memory:
        last = memory[-1]
        lines.append(f"- 结束时：最近观察 {last.get('recent_observations', 0)} 条"
                     f" / 待解问题 {last.get('open_questions', 0)} 条"
                     f" / 已验证事实 {last.get('verified_facts', 0)} 条"
                     f" / 钉住 {last.get('pins', 0)} 条"
                     f" / 计划阶段 {last.get('plan_index', 0)}")
        empty = [name for name, key in (("最近观察", "recent_observations"),
                                        ("待解问题", "open_questions"),
                                        ("计划阶段", "plan_index")) if not last.get(key)]
        lines.append("- 仍然为空的通道：" + ("、".join(empty) if empty else "无"))
    if projections:
        sizes = [int(p.get("state_block_chars", 0)) for p in projections]
        stubs = [int(p.get("stubbed_observations", 0)) for p in projections]
        lines.append(f"- 状态块字符数：平均 {sum(sizes) // max(1, len(sizes))}，最大 {max(sizes)}")
        lines.append(f"- 投影里去重的重复观察：共 {sum(stubs)} 条")
    return "\n".join(lines) + "\n"


def write_report(run_dir: Path, out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(build_report(run_dir), encoding="utf-8")
    return out_path
