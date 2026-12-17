"""Stage-three hardening: 401/403 feedback, dynamic auth skill routing and output recovery."""
from __future__ import annotations

from pathlib import Path

from ctf_harness.adapters.local_dir import LocalChallengeAdapter
from ctf_harness.config import PROJECT_ROOT, Settings
from ctf_harness.core.context_manager import ContextManager
from ctf_harness.core.events import EventLog
from ctf_harness.core.observation_reducer import (
    reduce_tool_observation,
    reduce_web_observation,
)
from ctf_harness.core.orchestrator import Orchestrator, _truncation_feedback
from ctf_harness.models.events import EventType
from ctf_harness.models.run import RunManifest, RunState
from ctf_harness.models.tool import ToolCall, ToolResult, ToolStatus
from ctf_harness.sandbox.base import ExecOutcome
from ctf_harness.skills.router import SkillRouter
from ctf_harness.tools.artifact import ArtifactStore
from ctf_harness.tools.executor import SandboxExecutor
from ctf_harness.tools.workspace import Workspace


CHALLENGE = {"title": "T", "network_profile": "authorized_remote",
             "description": "d", "categories": ["web"]}
REFS = ["artifact://sha256/" + "a" * 64]


def _orchestrator_state(tmp_path: Path):
    router = SkillRouter(PROJECT_ROOT / "skill_registry")
    orch = Orchestrator(settings=Settings.load(), skill_router=router)
    state = RunState(run_id="R-test")
    ctx = ContextManager()
    ctx.start(state, CHALLENGE)
    events = EventLog(tmp_path / "events.jsonl", "R-test")
    manifest = RunManifest(run_id="R-test", challenge_id="challenge-test")
    return orch, state, ctx, events, manifest


def test_a_401_without_a_challenge_does_not_assume_basic_auth():
    reduced = reduce_web_observation(
        "http://target/api/private", 401, {}, b"<html>Unauthorized</html>",
    )
    assert "auth_hint:" in reduced
    assert "Bearer/JWT" in reduced
    assert "Cookie" in reduced
    assert "不要默认必须用 Basic" in reduced
    assert "forbidden_hint:" not in reduced


def test_a_bearer_challenge_points_at_the_scheme_it_actually_requests():
    reduced = reduce_web_observation(
        "http://target/api/private",
        401,
        {"WWW-Authenticate": 'Bearer realm="api"'},
        b'{"error":"token required"}',
    )
    assert "auth_hint:" in reduced
    assert "Bearer/JWT" in reduced
    assert "这个站点用 HTTP Basic 认证" not in reduced


def test_a_403_is_a_generic_policy_boundary_not_only_ssrf():
    reduced = reduce_web_observation(
        "http://target/api/orders", 403, {}, b"<html>Forbidden</html>",
    )
    assert "forbidden_hint:" in reduced
    assert "localhost" in reduced
    assert "角色/scope" in reduced
    assert "代理" in reduced
    assert "不要盲试弱密钥" in reduced


def test_a_generic_400_is_not_misread_as_path_traversal():
    reduced = reduce_web_observation(
        "http://target/api/diagnostics?host=127.0.0.1",
        400,
        {"Content-Type": "application/json"},
        b'{"error":"invalid host"}',
    )
    assert "knowledge_hint:" not in reduced
    assert "路径穿越" not in reduced


def test_a_wrapped_http_error_asks_for_the_lost_response_headers_and_body():
    reduced = reduce_web_observation(
        "http://target/proxy",
        200,
        {},
        b'{"ok":false,"error":"HTTP Error 403: Forbidden"}',
    )
    assert "http_auth_hint:" in reduced
    assert "HTTPError" in reduced
    assert "响应头" in reduced
    assert "正文" in reduced


def test_long_exec_output_keeps_its_trailing_diagnostic_and_warns_about_truncation():
    summary = "x" * 6000 + "\n[exec_hint] 保留这条诊断"
    reduced = reduce_tool_observation("sandbox.exec", summary, truncated=True)
    assert "truncation_hint:" in reduced
    assert "[exec_hint] 保留这条诊断" in reduced
    assert "artifact.read" in reduced
    assert len(reduced) <= 2500


def test_truncation_feedback_distinguishes_full_artifact_from_artifact_cut():
    preview = ToolResult(
        tool_call_id="TC-1", status=ToolStatus.ok, exit_code=0,
        summary="preview", truncated=True, truncated_reason="model_preview_limit",
    )
    message = _truncation_feedback(preview, REFS)
    assert "truncation_hint:" in message
    assert "完整内容已保存在 artifact" in message
    assert "artifact.read(keyword=...)" in message

    artifact_cut = ToolResult(
        tool_call_id="TC-2", status=ToolStatus.ok, exit_code=0,
        summary="preview", truncated=True, truncated_reason="artifact_limit",
    )
    message = _truncation_feedback(artifact_cut, REFS)
    assert "观察和 artifact 都只有前缀" in message
    assert "分批获取" in message


class _FakeSandbox:
    def execute(self, argv, cwd, timeout, stdin):
        return ExecOutcome(
            ToolStatus.ok, 0,
            b"urllib.error.HTTPError: HTTP Error 403: Forbidden\n",
            b"", 1,
        )


def test_sandbox_exec_403_hint_is_scheme_neutral(tmp_path: Path):
    executor = SandboxExecutor(
        Workspace(tmp_path / "ws"),
        ArtifactStore(tmp_path / "run", "R-test"),
        _FakeSandbox(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
    )
    result = executor.execute("sandbox.exec", {"argv": ["python3", "-c", "print(1)"]})
    summary = result.result.summary
    assert "HTTP 403" in summary
    assert "HTTPError" in summary
    assert "Bearer/JWT" in summary
    assert "必须是 `req.add_header('Authorization', 'Basic '" not in summary


def test_auth_observation_injects_web_auth_skill_and_pins_its_version(tmp_path: Path):
    orch, state, ctx, events, manifest = _orchestrator_state(tmp_path)
    action = ToolCall(tool_name="web.request",
                      arguments={"url": "http://target/api/private"})
    result = ToolResult(
        tool_call_id="TC-1", status=ToolStatus.ok, exit_code=403,
        summary="HTTP 403 http://target/api/private\nWWW-Authenticate: Bearer",
    )
    summary = "HTTP 403 http://target/api/private\nWWW-Authenticate: Bearer"
    env = {"skills_enabled": True}

    orch._maybe_inject_auth_skill(env, ctx, state, events, manifest, action, result, summary)

    assert "web-auth" in state.context.injected_skills
    assert "web-auth" in state.context.selected_skills
    assert manifest.skill_versions["web-auth"] == "1.5.0"
    loaded = [e for e in events.read_all() if e.event_type == EventType.skill_loaded]
    assert loaded and loaded[-1].data["mode"] == "evidence_triggered"
    assert any("[技能规则 web-auth]" in (m.content or "") for m in state.context.messages)

    orch._maybe_inject_auth_skill(env, ctx, state, events, manifest, action, result, summary)
    assert len([e for e in events.read_all() if e.event_type == EventType.skill_loaded]) == len(loaded)


def test_auth_skill_is_not_injected_when_the_observation_is_unrelated(tmp_path: Path):
    orch, state, ctx, events, manifest = _orchestrator_state(tmp_path)
    action = ToolCall(tool_name="web.request",
                      arguments={"url": "http://target/api/diagnostics"})
    result = ToolResult(
        tool_call_id="TC-1", status=ToolStatus.ok, exit_code=400,
        summary='HTTP 400 http://target/api/diagnostics\n{"error":"invalid host"}',
    )
    orch._maybe_inject_auth_skill(
        {"skills_enabled": True}, ctx, state, events, manifest,
        action, result, result.summary,
    )
    assert "web-auth" not in state.context.injected_skills


def test_repeated_403_on_the_same_endpoint_emits_one_boundary_question(tmp_path: Path):
    orch, state, ctx, _events, _manifest = _orchestrator_state(tmp_path)
    env: dict = {}
    for attempt in range(4):
        action = ToolCall(
            tool_name="web.request",
            arguments={"url": f"http://target/api/orders?attempt={attempt}"},
        )
        result = ToolResult(
            tool_call_id=f"TC-{attempt}", status=ToolStatus.ok, exit_code=403,
            summary="HTTP 403 Forbidden",
        )
        orch._note_auth_denials(env, ctx, state, action, result, result.summary)
    feedback = [item for item in state.context.failure_memory
                if item.startswith("auth_boundary_hint:")]
    assert len(feedback) == 1
    assert "同一个端点已经出现 4 次 401/403" in feedback[0]
    assert sum("拒绝发生在哪一层" in q for q in state.context.open_questions) == 1


def test_many_auth_denials_in_one_script_output_trigger_the_same_feedback(tmp_path: Path):
    orch, state, ctx, _events, _manifest = _orchestrator_state(tmp_path)
    summary = (
        "a HTTP Error 401: Unauthorized\n"
        "b HTTP Error 403: Forbidden\n"
        "c HTTP Error 401: Unauthorized\n"
    )
    action = ToolCall(tool_name="sandbox.exec", arguments={"argv": ["python3", "probe.py"]})
    result = ToolResult(
        tool_call_id="TC-1", status=ToolStatus.ok, exit_code=0, summary=summary,
    )
    orch._note_auth_denials({}, ctx, state, action, result, summary)
    assert any(item.startswith("auth_boundary_hint:") for item in state.context.failure_memory)
    assert any("拒绝发生在哪一层" in q for q in state.context.open_questions)


def test_router_selects_web_auth_when_401_evidence_names_auth_terms():
    loaded = LocalChallengeAdapter().load(PROJECT_ROOT / "challs" / "rsa-basic")
    facts = [(
        "入口 http://target HTTP 401 Unauthorized login required bearer token role scope",
        [],
    )]
    scored = SkillRouter(PROJECT_ROOT / "skill_registry").candidates_with_scores(loaded, facts)
    scores = {skill.name: score for score, skill in scored}
    assert scores.get("web-auth", 0) >= 4


def test_repeated_script_auth_failure_does_not_hardcode_basic_auth(tmp_path: Path):
    orch, state, ctx, _events, _manifest = _orchestrator_state(tmp_path)
    env: dict = {}
    action = ToolCall(tool_name="sandbox.exec", arguments={"argv": ["python3", "probe.py"]})
    result = ToolResult(
        tool_call_id="TC-1", status=ToolStatus.execution_error,
        summary="urllib.error.HTTPError: HTTP Error 401: Unauthorized",
    )
    Orchestrator._note_tool_failure(env, state, action, result, ctx)
    Orchestrator._note_tool_failure(env, state, action, result, ctx)
    assert any("不要一律猜 Basic" in item for item in state.context.failure_memory)
    assert not any("认证头少了 'Basic ' 前缀" in item
                   for item in state.context.failure_memory)
