"""Reflector: turn one run into candidate lessons.

The reflection is done by the model, but the model does not decide what is
kept. Every statement it returns is checked locally against the two scope
gates of `lesson.py` and against the scene vocabulary; a statement that fails
is dropped, not repaired. When the model is unavailable the deterministic
fallback only states what the trajectory itself proves (an action that
repeatedly returned the same observation, a rejection with a recorded reason,
or an exhausted budget with repetition/no-progress evidence). A verified run
does not invent a failure lesson merely because a candidate was delivered.

The reflector never sees the answer: the run's own candidate value is
blanked before the prompt is built, so a lesson cannot quote it.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .lesson import (
    Lesson,
    LessonType,
    ScopeVerdict,
    sanitize_arguments,
    scene_vocabulary,
    scrub_run_secrets,
)
from .trajectory import Trajectory


MAX_LESSONS = 4

_SYSTEM_PROMPT = """你是 CTF 解题经验沉淀器。给你一次解题过程的客观事实，请提炼出可复用的经验。

一条经验必须同时满足：
1. 场景（scene）：只能从给定列表中选一个，表示这是哪一类漏洞/工作场景的经验。
2. 类型（type）：technique=手法；pitfall=这个场景下的坑；verification=怎么确认一件事真的成立；workflow=怎么用工具/排预算。
3. 线索（cue）：目标输出里**可观察**到的信号——状态码、响应头、参数名、文件名、报错文本、页面结构等。要能被下一次解题"认出来"。
4. 经验（lesson）：从线索能推出的结论，一句话。
5. 下一步（next_step）：看到线索后**具体做什么**，必须点出工具名（web.request / sandbox.exec / artifact.read / knowledge.lookup ...）、HTTP 动词或具体载荷片段。

禁止：
- 出现题号、运行 ID、具体 IP/端口、flag 字面量、摘要值。
- 只写"要仔细""注意安全"这类没有可执行内容的空话。
- 把整次解题过程复述一遍。一条经验只讲一件事。

成功经验和失败经验都要写：失败时写清楚"卡在哪、为什么卡住、下一步换什么"。

只输出下面这个 JSON，不要 markdown 代码块，不要任何解释文字：
{"lessons":[{"scene":"<场景>","type":"<technique|pitfall|verification|workflow>","cue":"<可观察线索>","lesson":"<一句话结论>","next_step":"<具体动作>","confidence":0.0}]}

最多 4 条，按重要程度从高到低排列。"""


def _extract_json(text: str) -> dict[str, Any] | None:
    """The JSON object in the model's answer, wherever it put it."""
    if not text:
        return None
    body = text.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)\s*```", body, re.DOTALL)
    if fence:
        body = fence.group(1).strip()
    try:
        parsed = json.loads(body)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        pass
    start = body.find("{")
    while start >= 0:
        depth = 0
        for index in range(start, len(body)):
            if body[index] == "{":
                depth += 1
            elif body[index] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        parsed = json.loads(body[start:index + 1])
                    except ValueError:
                        break
                    return parsed if isinstance(parsed, dict) else None
        start = body.find("{", start + 1)
    return None


_BULLET_FIELD = re.compile(r"^\s*[-*]\s*(scene|type|cue|lesson|next_step|confidence)\s*[:：]\s*(.*)$")


def _parse_bullets(text: str) -> list[dict[str, Any]]:
    """The lesson list in the shape a model writes when it ignores the JSON.

    The bullet form is unambiguous - one `- field: value` per line - so it is
    worth reading rather than throwing the answer away. A model that was
    asked for JSON and answered with prose still had something to say.
    """
    out: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    for line in (text or "").splitlines():
        match = _BULLET_FIELD.match(line)
        if not match:
            if not line.strip() and current:
                continue
            continue
        key, value = match.group(1), match.group(2).strip()
        if key == "scene" and current:
            out.append(current)
            current = {}
        current[key] = value
    if current:
        out.append(current)
    return [item for item in out if item.get("cue") and item.get("lesson")]


def _parse_lessons(text: str) -> list[dict[str, Any]]:
    """The lessons in the model's answer, in whichever shape it wrote them."""
    parsed = _extract_json(text)
    if parsed:
        raw = parsed.get("lessons")
        if isinstance(raw, list):
            return [item for item in raw if isinstance(item, dict)]
        if isinstance(raw, dict):
            return [raw]
    return _parse_bullets(text)


def _summarise_arguments(arguments: dict[str, Any]) -> str:
    """The arguments of one action, short enough to read in a prompt."""
    if not arguments:
        return ""
    parts: list[str] = []
    for key, value in arguments.items():
        if isinstance(value, str):
            text = value if len(value) <= 160 else value[:160] + "…"
        elif isinstance(value, (int, float, bool)) or value is None:
            text = str(value)
        elif isinstance(value, (dict, list)):
            text = json.dumps(value, ensure_ascii=False, default=str)[:160]
        else:
            text = str(value)[:160]
        parts.append(f"{key}={text}")
    return " ".join(parts)[:500]


def _selected_steps(traj: Trajectory, limit: int = 40) -> list[int]:
    """Deterministically sample a long trajectory around the meaningful steps.

    The first 60 steps are not the whole story: a failure often happens in the
    last few turns, and the step that produced the candidate may be late.  The
    sampler always keeps the opening, the closing, decisive steps and repeats,
    then fills the remaining slots evenly through the middle.
    """
    total = len(traj.steps)
    if total <= limit:
        return list(range(total))
    keep: set[int] = set(range(min(6, total)))
    keep.update(range(max(0, total - 12), total))
    for index in traj.decisive:
        for neighbour in (index - 1, index, index + 1):
            if 0 <= neighbour < total:
                keep.add(neighbour)
    for repeat in traj.repeats[:8]:
        for index in (repeat.get("indices") or [repeat.get("first_index")])[:4]:
            if isinstance(index, int) and 0 <= index < total:
                keep.add(index)
    if len(keep) < limit:
        remaining = limit - len(keep)
        candidates = [index for index in range(total) if index not in keep]
        if remaining >= len(candidates):
            keep.update(candidates)
        elif remaining > 0:
            for slot in range(remaining):
                position = round((slot + 1) * (len(candidates) - 1) / (remaining + 1))
                keep.add(candidates[position])
    return sorted(keep)[:limit]


def build_facts(traj: Trajectory, scenes: list[str]) -> str:
    """The prompt payload: the facts of the run, nothing else.

    Every text that goes into the prompt is scrubbed of this run's own
    values first: the answer and the target address must not reach the
    reflector, or a lesson would quote them back.
    """
    def clean(text: str) -> str:
        return scrub_run_secrets(text, traj.secrets, redact_query_values=True)

    lines: list[str] = []
    verdict = f" 外部裁定={traj.verdict}" if traj.verdict else ""
    lines.append(
        f"结果: outcome={traj.outcome} origin={traj.origin} "
        f"status={traj.status or 'unknown'} verification={traj.verification or 'unknown'}"
        f"{verdict}"
    )
    lines.append(
        f"动作数: {len(traj.steps)}  模型请求: {traj.model_requests}  已知 token: {traj.tokens}"
    )
    if traj.stop_code:
        lines.append(f"停止原因: {traj.stop_code}")
    if traj.error:
        lines.append(f"错误: {clean(traj.error)[:300]}")
    if traj.candidate_status:
        lines.append(f"候选状态: {traj.candidate_status}")
    if traj.rejection_reasons:
        lines.append("验收/停止原因:")
        for reason in traj.rejection_reasons[:5]:
            lines.append(f"  - {clean(reason)[:300]}")
    lines.append(f"可选场景: {', '.join(scenes)}")
    if traj.facts:
        lines.append("已确认的目标事实:")
        for fact in traj.facts[-10:]:
            lines.append(f"  - {clean(fact)[:400]}")
    if traj.open_questions:
        lines.append("未解决的问题:")
        for question in traj.open_questions[-6:]:
            lines.append(f"  - {clean(question)[:300]}")
    if traj.notes:
        lines.append("模型自述:")
        for note in traj.notes[:4]:
            lines.append(f"  - {clean(note)[:600]}")
    if traj.observations:
        lines.append("最近观察:")
        for observation in traj.observations[-5:]:
            lines.append(f"  - {clean(observation)[:400]}")
    lines.append("动作序列:")
    decisive = set(traj.decisive)
    selected = _selected_steps(traj)
    if len(selected) < len(traj.steps):
        lines.append(f"  （共 {len(traj.steps)} 步，按关键步骤与首尾确定性采样 {len(selected)} 步）")
    for index in selected:
        step = traj.steps[index]
        sanitized = sanitize_arguments(step.arguments, traj.secrets,
                                       redact_query_values=True)
        args = clean(_summarise_arguments(sanitized if isinstance(sanitized, dict) else {}))
        summary = re.sub(r"\s+", " ", clean(step.summary))[:200]
        markers = ""
        if step.index in decisive:
            markers += " [关键步骤]"
        if step.state == "unchanged":
            markers += " [观察无变化]"
        lines.append(f"  #{step.index} {step.tool}({args}) -> {summary}{markers}")
    if traj.repeats:
        lines.append("重复动作:")
        for repeat in traj.repeats[:8]:
            same = "观察完全相同" if repeat["same_observation"] else "观察有变化"
            lines.append(f"  - {repeat['tool']} 重复 {repeat['count']} 次，{same}")
    return "\n".join(lines)


class Reflector:
    """Ask the model for lessons, then keep only what passes the local gates."""

    def __init__(self, gateway: Any = None, *, scenes: list[str] | None = None,
                 max_lessons: int = MAX_LESSONS):
        self.gateway = gateway
        self.scenes = scenes or []
        self.max_lessons = max_lessons

    # --- public ---
    def reflect(self, traj: Trajectory) -> list[Lesson]:
        """The lessons of one run; never empty when the fallback can speak."""
        if not (traj.steps or traj.facts or traj.rejection_reasons or traj.error):
            return []
        lessons: list[Lesson] = []
        if self.gateway is not None:
            lessons = self._model_lessons(traj)
        if not lessons:
            lessons = derive_lessons(traj)
        return lessons[: self.max_lessons]

    # --- model ---
    def _model_lessons(self, traj: Trajectory) -> list[Lesson]:
        scenes = list(self.scenes)
        for name in traj.scene_names(3):
            if name not in scenes:
                scenes.append(name)
        # The scenes the run's own text looks like come first: the list is
        # read as "the most likely one", and the model still has the last word.
        ranked = traj.scene_names(3)
        scenes = ranked + [name for name in scenes if name not in ranked]
        facts = build_facts(traj, scenes)
        request = {"scenes": scenes, "facts": facts}
        try:
            response = self.gateway.generate(
                [{"role": "system", "content": _SYSTEM_PROMPT},
                 {"role": "user", "content": json.dumps(request, ensure_ascii=False)}],
                [],
                {"max_output_tokens": 2048, "thinking": False},
                purpose="reflect",
            )
        except Exception:  # noqa: BLE001 - a reflection failure must not break the run
            return []
        out: list[Lesson] = []
        for raw in _parse_lessons(getattr(response, "text", "") or ""):
            lesson = self._validate(raw, traj, scenes)
            if lesson is not None:
                out.append(lesson)
        return out

    def _validate(self, raw: Any, traj: Trajectory, scenes: list[str]) -> Lesson | None:
        """One model statement, checked locally."""
        if not isinstance(raw, dict):
            return None
        scene = str(raw.get("scene") or "").strip()
        if scene not in scenes:
            return None
        try:
            lesson_type = LessonType(str(raw.get("type") or "technique"))
        except ValueError:
            return None
        cue = scrub_run_secrets(str(raw.get("cue") or ""), traj.secrets)
        cue = scrub_run_secrets(cue, traj.secrets, redact_query_values=True)
        text = scrub_run_secrets(str(raw.get("lesson") or ""), traj.secrets,
                                 redact_query_values=True)
        next_step = scrub_run_secrets(str(raw.get("next_step") or ""), traj.secrets,
                                      redact_query_values=True)
        try:
            confidence = float(raw.get("confidence", 0.5))
        except (TypeError, ValueError):
            confidence = 0.5
        evidence: list[str] = []
        for index in traj.decisive:
            refs = traj.steps[index].artifact_refs if index < len(traj.steps) else []
            if refs:
                evidence.append(refs[0])
        lesson = Lesson(
            scene=scene,
            lesson_type=lesson_type,
            cue=cue,
            lesson=text,
            next_step=next_step,
            origin=traj.origin,
            confidence=confidence,
            evidence=evidence,
            runs=[traj.run_id],
            tasks=[traj.task_id] if traj.task_id else [],
            challenges=[traj.challenge_id] if traj.challenge_id else [],
        )
        verdict, _reason = lesson.scope()
        if verdict is not ScopeVerdict.ok:
            return None
        return lesson


_CONSOLIDATE_PROMPT = """你是 CTF 经验归纳器。下面是同一个场景（{scene}）、同一类型（{type}）下，
多次解题各自沉淀出的候选经验。请按"讲的是不是同一件事"把它们分组，并把每一组合并成一条
更通用、但仍然可观察、可执行的经验。

规则：
1. 只合并真正同类的经验；不同的经验必须分开，哪怕同属一个场景。
2. 合并后的线索必须是各成员**共有的可观察信号**；不要为了通用而丢掉可观察性。
3. 合并后的下一步必须是各成员下一步的公共做法。
4. 不得出现题号、运行 ID、具体地址、flag 字面量。
5. 路径里如果出现某个目标私有的实例文件名（带序号的 xss1.css / level2.php 之类），
   改写成通用形式（xssN.css），不要把一张路径表抄进经验。
6. 只输出真正由至少 2 条候选共同支持的分组；不要把单条候选写进 clusters，
   也不要为了覆盖全部候选而强行合并不同的经验。

只输出 JSON：
{{"clusters":[{{"members":[0,1],"cue":"<可观察线索>","lesson":"<一句话结论>","next_step":"<具体动作>","confidence":0.0}}]}}"""


class Consolidator:
    """Merge the lessons of one scene and type that say the same thing.

    Text similarity is a weak signal: two runs that learned the same thing
    word it differently, and the similarity of the two statements can be as low
    as 0.15. Judging "is this the same experience" needs the model - this is
    the consolidation step of ExpeL, and the model only proposes the grouping,
    the local scope gates still decide whether the result may be kept.
    """

    def __init__(self, gateway: Any = None):
        self.gateway = gateway

    def consolidate(self, scene: str, lesson_type: str,
                    candidates: list[Lesson],
                    min_members: int = 2) -> list[dict[str, Any]]:
        """The clusters of one (scene, type) group."""
        if self.gateway is None or len(candidates) < max(2, min_members):
            return []
        payload = [{
            "index": index,
            "cue": candidate.cue,
            "lesson": candidate.lesson,
            "next_step": candidate.next_step,
        } for index, candidate in enumerate(candidates)]
        prompt = _CONSOLIDATE_PROMPT.format(scene=scene, type=lesson_type)
        try:
            response = self.gateway.generate(
                [{"role": "system", "content": prompt},
                 {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
                [],
                {"max_output_tokens": 2048, "thinking": False},
                purpose="consolidate",
            )
        except Exception:  # noqa: BLE001 - a failed consolidation keeps the raw pool
            return []
        parsed = _extract_json(getattr(response, "text", "") or "")
        if not parsed:
            return []
        raw_clusters = parsed.get("clusters")
        if not isinstance(raw_clusters, list):
            return []
        return self._validate(raw_clusters, candidates, min_members=max(2, min_members))

    def _validate(self, raw_clusters: list[Any],
                  candidates: list[Lesson], *, min_members: int = 2) -> list[dict[str, Any]]:
        """The model's grouping, checked locally."""
        out: list[dict[str, Any]] = []
        used: set[int] = set()
        for raw in raw_clusters:
            if not isinstance(raw, dict):
                continue
            members = raw.get("members")
            if not isinstance(members, list) or not members:
                continue
            indices = _member_indices(members, len(candidates))
            if len(set(indices)) < min_members or used.intersection(indices):
                continue
            used.update(indices)
            merged = Lesson(
                scene=candidates[indices[0]].scene,
                lesson_type=candidates[indices[0]].lesson_type,
                cue=str(raw.get("cue") or ""),
                lesson=str(raw.get("lesson") or ""),
                next_step=str(raw.get("next_step") or ""),
                origin=candidates[indices[0]].origin,
                confidence=float(raw.get("confidence", 0.6) or 0.6),
            )
            verdict, _reason = merged.scope()
            if verdict is not ScopeVerdict.ok:
                continue
            # A merged statement must still be about the members it claims.
            if not all(_shares_anchor(merged, candidates[index]) for index in indices):
                continue
            out.append({
                "members": indices,
                "cue": merged.cue,
                "lesson": merged.lesson,
                "next_step": merged.next_step,
                "confidence": merged.confidence,
            })
        return out


def _shares_anchor(merged: Lesson, member: Lesson) -> bool:
    """Does the merged statement still talk about what the member talked about.

    A fraction, not a count: two statements can share two common words and
    still be about completely different things.
    """
    return merged.similarity(member) >= 0.12


def _member_indices(members: list[Any], count: int) -> list[int]:
    """The member indices, whether the model counted from 0 or from 1."""
    raw = [int(index) for index in members if isinstance(index, int)]
    if not raw:
        return []
    if 0 in raw:
        return [index for index in raw if 0 <= index < count]
    if max(raw) <= count:
        # One-based numbering: the model counts the first candidate as 1.
        return [index - 1 for index in raw if 1 <= index <= count]
    return [index for index in raw if 0 <= index < count]


def derive_lessons(traj: Trajectory) -> list[Lesson]:
    """The lessons that can be read off the trajectory without a model.

    These are deliberately few and deliberately generic: they are the facts
    the run itself proved, not an interpretation of it.
    """
    out: list[Lesson] = []
    names = traj.scene_names(1)
    scene = names[0] if names else "workflow"
    origin = traj.origin

    for repeat in traj.repeats:
        if not repeat["same_observation"] or repeat["count"] < 3:
            continue
        out.append(Lesson(
            scene=scene,
            lesson_type=LessonType.pitfall,
            cue=f"{repeat['tool']} 连续 {repeat['count']} 次执行，观察摘要逐字相同",
            lesson="同一个动作反复执行而观察没有任何变化，它在这个目标上已经不能提供新信息",
            next_step=(f"停止重复 {repeat['tool']}，换一个观察维度再试："
                       "看响应状态码与响应头，或用 artifact.read 定位新的页面片段"),
            origin=origin,
            confidence=0.6,
            runs=[traj.run_id],
            tasks=[traj.task_id] if traj.task_id else [],
            challenges=[traj.challenge_id] if traj.challenge_id else [],
        ))
        break

    if traj.outcome == "rejected" and (traj.rejection_reasons or traj.candidate_status == "rejected"):
        reason = scrub_run_secrets(
            traj.rejection_reasons[0] if traj.rejection_reasons else "验收器返回 REJECTED",
            traj.secrets,
            redact_query_values=True,
        )
        out.append(Lesson(
            scene="workflow",
            lesson_type=LessonType.verification,
            cue=f"候选被判为 REJECTED，拒绝原因：{reason[:160]}",
            lesson="被验收器拒绝的候选不能当作已解出；先核对候选是否原样来自目标实际输出，而不是来自自己的请求或推测",
            next_step=("用 artifact.read 重读产生候选的响应片段，并用 knowledge.lookup 对照该类场景的验证方式；"
                       "确认目标字节中确实包含候选后再 candidate.submit"),
            origin="failure",
            confidence=0.6,
            runs=[traj.run_id],
            tasks=[traj.task_id] if traj.task_id else [],
            challenges=[traj.challenge_id] if traj.challenge_id else [],
        ))

    no_progress_steps = sum(1 for step in traj.steps if step.state == "unchanged")
    exhaust_code = str(traj.stop_code or "").lower()
    budget_stop = (
        traj.outcome == "exhausted"
        or "budget_exhausted" in exhaust_code
        or "time_exhausted" in exhaust_code
        or "max_steps_reached" in exhaust_code
        or "tool_call_limit_exhausted" in exhaust_code
    )
    if budget_stop and (traj.repeats or no_progress_steps):
        repeat_note = (
            f"检测到 {len(traj.repeats)} 组重复动作"
            if traj.repeats else f"检测到 {no_progress_steps} 步无进展"
        )
        out.append(Lesson(
            scene="workflow",
            lesson_type=LessonType.workflow,
            cue=f"状态=EXHAUSTED，stop_code={traj.stop_code or 'unknown'}，{repeat_note}",
            lesson="在重复或无进展动作上继续消耗预算，会让运行在形成可验证候选前结束",
            next_step=("用 target.profile 或 web.request 固定入口与输入点，换一个参数/路径验证假设，"
                       "不要把同一动作原样重发；必要时用 knowledge.lookup 查该场景打法"),
            origin="failure",
            confidence=0.6,
            runs=[traj.run_id],
            tasks=[traj.task_id] if traj.task_id else [],
            challenges=[traj.challenge_id] if traj.challenge_id else [],
        ))

    # The fallback is held to the same gates as the model's answer: a lesson
    # that cannot be told apart from a slogan does not get in either.
    return [lesson for lesson in out if lesson.scope()[0] is ScopeVerdict.ok]


def build_scenes(skill_names: list[str]) -> list[str]:
    """The scenes the reflector may file a lesson under."""
    return scene_vocabulary(skill_names)
