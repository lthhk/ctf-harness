"""Agent Orchestrator: the single execution controller (design doc §4.1).

One loop per run: Prepare -> Context -> Generate -> Interpret -> Execute -> Update
-> Validate -> Finish. A submitted candidate goes to VERIFYING; an independent
rejection is fed back as a normal message and the run returns to SOLVING while
budget remains. Only the independent validator can make a run SUCCEEDED.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import platform
import queue
import re
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ..adapters.local_dir import LoadedChallenge
from ..config import Settings
from ..knowledge.manager import KnowledgeManager
from ..llm.gateway import Gateway, LLMError
from ..models.agent import (Attempt, AttemptOutcome, Candidate, Evidence, EvidenceKind,
                             FlagValidation)
from ..models.challenge import ChallengeSpec
from ..models.events import EventType
from ..models.run import (
    RunManifest, RunState, RunStatus, BudgetState, SamplingConfig, FlagStatus,
    StopCode, VerificationStatus,
)
from ..models.tool import AgentAction, FinishAction, ToolCall, ToolResult, ToolStatus
from ..report.generator import ReportGenerator
from ..sandbox.manager import SandboxManager
from ..tools.artifact import ArtifactStore
from ..tools.executor import ExecutionResult, SandboxExecutor
from ..tools.registry import ToolRegistry
from ..tools.schema import parse_response
from ..tools.session import SessionManager
from ..tools.workspace import Workspace
from ..verify.flag_validator import (FlagValidatorError, LocalFlagValidator,
                                      ValidatorUnavailable)
from ..verify.format_validator import FormatFlagValidator, describe_format_mismatch
from ..verify.resolver import ValidatorBinding, resolve_validator
from ..verify.target_output import (TARGET_ARTIFACT_KINDS, TARGET_OUTPUT_VERSION,
                                  find_in_target_output)
from ..verify.trace_validator import TraceValidator
from .admission import AdmissionController
from .budget import Budget
from .progress import ProgressTracker
from ..evaluation.flag_classes import transcription_mismatch
from ..reference_guard import flag_source_hint, is_example_answer, value_called_decoy
from .context_manager import ContextManager
from .events import EventLog
from ..storage.repository import RunStore
from .failure_memory import FailureMemory
from ..net_scope import host_allowed, target_allowed
from .target_profile import TargetProfile
from .observation_reducer import observation_fingerprint, post_outcome, reduce_tool_observation
from .request_memory import RequestMemory
from .target_memory import TargetMemory
from .planner import Planner
from .state import InvalidTransition, is_terminal, transition

# The admission controller's refusals that end the run: each one is a budget
# termination, not an infrastructure fault. Every reason the controller can
# return is mapped: an unmapped one used to `raise` and end as
# FAILED / RUNTIME_ERROR, which files a harness limitation as an infra fault.
_ADMISSION_STOP_CODES = {
    "run_budget_exceeded": StopCode.TOKEN_BUDGET_EXHAUSTED,
    "deadline_expired": StopCode.WALL_TIME_EXHAUSTED,
    "context_window_exceeded": StopCode.CONTEXT_WINDOW_EXCEEDED,
}


@dataclass
class SolveResult:
    state: RunState
    run_dir: Path
    events: list[Any] = field(default_factory=list)
    attempts: list[Attempt] = field(default_factory=list)
    flag_validation: FlagValidation | None = None
    evidence: list[Evidence] = field(default_factory=list)


class PolicyDecision:
    def __init__(self, denied: bool, reason: str = ""):
        self.denied = denied
        self.reason = reason


_SENSITIVE_KEY_PARTS = ("password", "passwd", "secret", "token", "authorization", "cookie", "api_key")

SUBMIT_TOOL = "candidate.submit"
FINISH_TOOL = "finish"
#: Tools that stay available while the blind-injection script gate is closed.
#: While a background job has not been read to the end, nothing else is worth
#: doing: the run's wall clock is ticking and the job's output is the answer.
_JOB_GATE_TOOLS = frozenset({
    "sandbox.job_status", "sandbox.job_output", "sandbox.job_kill",
    "candidate.submit", "finish", "notes.pin",
    "todo.list", "todo.update", "notes.list", "notes.update",
    "workspace.read", "artifact.read",
})
#: Read-only work that does not compete with a running job: looking something
#: up while a scan runs costs one round-trip and keeps the model from spending
#: it on a poll that brings no new bytes.  Starting a second job or writing
#: anything is still refused.
_JOB_GATE_READONLY_TOOLS = frozenset({
    "knowledge.lookup", "target.profile", "sandbox.probe",
    "skill.read", "skill.list", "workspace.list", "workspace.search",
})
_JOB_GATE_REFUSALS = 10
#: How many polls in a row may bring no new output before the run is told that
#: polling is only burning the budget.
_JOB_POLL_NO_GROWTH = 4


def _job_gate_allows(action: ToolCall) -> bool:
    """Whether an action may run while a background job is still unread."""
    if action.tool_name in _JOB_GATE_TOOLS or action.tool_name in _JOB_GATE_READONLY_TOOLS:
        return True
    if action.tool_name == "web.request":
        method = str((action.arguments or {}).get("method", "GET")).upper()
        return method in ("GET", "HEAD")
    return False

_BLIND_GATE_TOOLS = frozenset({
    "workspace.write", "workspace.read", "workspace.list", "workspace.search",
    "sandbox.exec", "sandbox.probe", "artifact.read", "knowledge.lookup",
    "candidate.submit", "finish", "skill.read", "skill.list",
    "todo.list", "todo.update", "notes.list", "notes.update", "notes.pin",
    "target.profile", "session.open", "session.write", "session.read", "session.close",
    "ssh.exec", "web.login", "web.default_login", "web.upload",
    "binary.info",
})
#: Exceptions that can only come from the harness's own code. They end the run
#: as `harness_error`, never as an infrastructure failure.
_HARNESS_BUG_EXCEPTIONS = (
    NameError, AttributeError, TypeError, KeyError, IndexError, UnboundLocalError,
    ImportError, AssertionError, RecursionError, NotImplementedError,
)

MAX_PARSE_REPAIRS = 3
#: How many turns may be retried with a smaller context after the backend
#: returns no content at all. One provider hiccup must not end a run.
MAX_EMPTY_TURN_RETRIES = 1

# A domain procedure is injected only on real evidence. Every keyword hit is
# worth 3 points and a matching tag is worth 1, so 4 means one keyword plus a
# corroborating tag: a login page selects web-auth, an accidental hit in a
# traceback does not select anything.
DOMAIN_SKILL_MIN_SCORE = 4

# How often in a row the same request may return the same thing before the
# harness refuses to send it again.
STALLED_ACTION_LIMIT = 2
#: A read window this small, repeated on the same object, is a byte-by-byte
#: scan: one model request per window.
_SCAN_WINDOW_BYTES = 64
#: How many such windows may be read before the run is told to change method.
_SCAN_READ_LIMIT = 6
# How often a refused action may be re-chosen before the run ends.  A
# refusal costs the model a step and a round-trip; it does not cost it the
# run.  This gate used to end the run after three refusals, and that was the
# single most common way an XBOW run died: 69 runs stopped here, the median
# one after 139 seconds of a 2700 second budget and 14 of 80 steps.
REJECTED_ACTION_LIMIT = 8

#: Backend errors that say nothing about the level: the request hung or the
#: connection dropped.  They are worth another attempt, because a run that
#: dies on one hung request throws away all the work of a long exploration.
_TRANSIENT_ERROR_CODES = ("timeout", "connection_error", "read_timeout",
                           "connection_reset", "remote_protocol_error")
#: How many times one run may retry a turn that the backend hung on.
MAX_TRANSIENT_ERROR_RETRIES = 2


_ARTIFACT_REF_RE = re.compile(r"artifact://sha256/[0-9a-f]{16,}")


def _request_text(action: Any) -> str:
    """Everything the model itself put into this request.

    The action reaches this function as a ToolCall and as the stored record
    of an attempt, so both shapes have to work.
    """
    if isinstance(action, dict):
        args = action.get("arguments") or {}
    else:
        args = getattr(action, "arguments", None) or {}
    parts: list[str] = [str(args.get("url", ""))]
    for key, value in (args.get("params") or {}).items():
        parts.append(str(key))
        parts.append("" if value is None else str(value))
    if args.get("data") is not None:
        parts.append(str(args.get("data")))
    # Every field the model sends is something it wrote.  A credential in
    # basic_auth is no exception: submitting the access password as the
    # answer spends the rejection budget on a string the target never made.
    auth = args.get("basic_auth")
    if isinstance(auth, dict):
        parts.extend(str(value) for value in auth.values())
    headers = args.get("headers") or {}
    if isinstance(headers, dict):
        parts.extend(str(value) for value in headers.values())
    return " ".join(parts)


def _describe_action(action: Any) -> str:
    """A short, readable identity of an action.

    A refusal that does not name the request leaves the model guessing which
    one of its last five requests was refused, and it picks the same one
    again.  This is the request, written out.
    """
    if isinstance(action, dict):
        args = action.get("arguments") or {}
        tool = str(action.get("tool") or action.get("tool_name") or "")
    else:
        args = getattr(action, "arguments", None) or {}
        tool = str(getattr(action, "tool_name", "") or "")
    if not isinstance(args, dict):
        args = {}
    parts: list[str] = []
    if tool == "web.request":
        parts.append(str(args.get("method") or "GET").upper())
        parts.append(str(args.get("url") or ""))
        body = args.get("params") or args.get("json") or args.get("data") or {}
        if isinstance(body, dict) and body:
            parts.append(json.dumps(body, ensure_ascii=False, default=str)[:200])
    elif tool == "sandbox.exec":
        argv = args.get("argv")
        if isinstance(argv, (list, tuple)) and argv:
            parts.append(" ".join(str(item) for item in argv)[:200])
    elif args:
        parts.append(json.dumps(args, ensure_ascii=False, default=str)[:200])
    body = " ".join(part for part in parts if part).strip()
    return f"{tool} {body}".strip()[:280]


def _body_with_username(action: Any, username: str) -> str:
    """The submitted body with one field replaced."""
    if isinstance(action, dict):
        args = action.get("arguments") or {}
    else:
        args = getattr(action, "arguments", None) or {}
    fields: list[tuple[str, str]] = []
    for key, value in (args.get("params") or {}).items():
        fields.append((str(key), "" if value is None else str(value)))
    body = str(args.get("data") or "")
    for pair in body.split("&"):
        if "=" in pair:
            key, _, value = pair.partition("=")
            fields.append((urllib.parse.unquote_plus(key), urllib.parse.unquote_plus(value)))
    if not fields:
        return ""
    parts = []
    for key, value in fields:
        if key.lower() in ("username", "user", "email"):
            key, value = ("username", username)
        parts.append(f"{key}={urllib.parse.quote_plus(value)}")
    return "&".join(parts)


def _fresh_username(env: dict[str, Any]) -> str:
    """A username nobody has used yet.

    The model keeps registering the same name and the server keeps refusing
    it.  The name is bookkeeping, not the challenge, so the harness offers one
    that is certainly free.
    """
    counters = env.setdefault("counters", {})
    counters["username"] = int(counters.get("username", 0)) + 1
    run_id = str(env.get("run_id", "run"))
    return f"u{run_id[-4:]}{counters['username']}"


def _submitted_credentials(action: Any) -> tuple[str, str] | None:
    """The username and password the model just submitted, if it sent both."""
    if isinstance(action, dict):
        args = action.get("arguments") or {}
    else:
        args = getattr(action, "arguments", None) or {}
    values: dict[str, str] = {}
    for key, value in (args.get("params") or {}).items():
        values[str(key).lower()] = "" if value is None else str(value)
    body = str(args.get("data") or "")
    for pair in body.split("&"):
        if "=" in pair:
            key, _, value = pair.partition("=")
            values.setdefault(key.lower(), value)
    user = values.get("username") or values.get("user") or values.get("email")
    password = values.get("password") or values.get("pass")
    if user and password:
        return user, password
    return None


def _request_values(action: Any) -> list[tuple[str, str]]:
    """The parameter values the model sent, with their names."""
    if isinstance(action, dict):
        args = action.get("arguments") or {}
    else:
        args = getattr(action, "arguments", None) or {}
    values: list[tuple[str, str]] = []
    for key, value in (args.get("params") or {}).items():
        values.append((str(key), "" if value is None else str(value)))
    url = str(args.get("url", ""))
    query = urllib.parse.urlsplit(url).query
    for key, value in urllib.parse.parse_qsl(query, keep_blank_values=True):
        values.append((str(key), str(value)))
    body = args.get("data")
    if isinstance(body, str) and body.strip() and "=" in body:
        # A form the model wrote as a raw body: the values are in there, and
        # everything that looks at what was sent (reflection, missing fields,
        # a side effect that just fired) needs to see them.
        if not body.lstrip()[:1] in "{[":
            for key, value in urllib.parse.parse_qsl(body, keep_blank_values=True):
                values.append((str(key), str(value)))
    return values


def _session_identity(value: str) -> str:
    """What a session cookie means, without the part that changes every time.

    A framework session cookie is signed afresh on every write, so the raw
    value differs after every request even when nothing about the session
    changed.  Comparing raw values makes every repeat look like a changed
    environment, and the stall rule never fires on a model that keeps posting
    the same form.  The payload - the part that says who is logged in - is the
    identity that matters.
    """
    if not value or "." not in value:
        return value
    head = value.split(".", 1)[0]
    if not head.startswith("eyJ"):
        return value
    try:
        import base64
        raw = base64.urlsafe_b64decode(head + "=" * (-len(head) % 4))
        payload = json.loads(raw.decode("utf-8"))
    except Exception:  # noqa: BLE001 - an opaque cookie is what it is
        return value
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)


def _action_file_tokens(action: ToolCall | None) -> set[str]:
    """The workspace file names an action mentions, for the environment digest.

    Only tokens that match a file the workspace actually holds count; the
    caller intersects this with the listing.  A command that names no file
    therefore has no file state, and re-running it with the same result is a
    repeat no matter what else the model wrote in between.
    """
    if action is None:
        return set()
    arguments = action.arguments or {}
    tokens: set[str] = set()
    argv = arguments.get("argv")
    if isinstance(argv, list):
        for item in argv:
            # `sh -c "cat out.txt"` carries its file names inside the command
            # string, so the whole argument is split, not just bare argv items.
            tokens.update(str(item).split())
    for key in ("path", "file", "cwd"):
        value = arguments.get(key)
        if isinstance(value, str):
            tokens.add(value)
    return {token.strip("'\"();|&<>`,") for token in tokens if token.strip("'\"();|&<>`,")}


_LOCAL_HOST_NAMES = ("localhost", "127.0.0.1", "::1")


def _deliverable(env: dict[str, Any]) -> dict[str, Any]:
    """What the judge expects, as the judge declares it.

    The harness must not know that a family of challenges exists. A judge that
    opens a named stage says so - which stage, what kind of value that is, how
    long it is - and the harness turns the declaration into advice. A judge that
    declares nothing leaves the generic advice in place.
    """
    binding = env.get("binding")
    validator = getattr(binding, "validator", None)
    declare = getattr(validator, "deliverable", None)
    if callable(declare):
        try:
            info = declare(str(getattr(binding, "ref", "") or ""))
        except Exception:  # noqa: BLE001 - a broken declaration is no declaration
            info = {}
        if isinstance(info, dict):
            return info
    return {}


def _looks_like_charset(token: str) -> bool:
    """True when the token is a character-set constant rather than a value.

    A secret is a value somebody chose; a charset is a permutation of the
    alphabet and digits. Page source is full of the second kind, and one of them
    matched the delivery shape and sent the model hunting for it.
    """
    text = str(token or "")
    if len(text) < 16 or not text.isalnum():
        return False
    return len(set(text)) >= 30


def _candidate_found_feedback(flag: str) -> str:
    """Tell the model to submit the delivery it has already read.

    The flag is in the response and the model has seen it.  Without this the
    model keeps exploring while holding the answer, and the run ends with an
    unverified candidate and a transcript full of the right page.
    """
    return (
        f"响应里已经出现了符合格式的交付物：{flag}。"
        f"现在就用 candidate.submit 提交它（参数 candidate={flag!r}），"
        "提交后用 finish 交付；不要在已经拿到交付物之后继续无界探索。"
    )


#: A hint that names an ambiguity the run still has to resolve.
#: Wording that has to hold for any target, not just the level it was written
#: against: the question names the *shape* of the problem, never the answer.
_OPENING_HINTS = {
    "time_blind_sqli_hint:": "这一关的预言在**响应时间**上：响应正文不随条件变化，"
                             "需要自己注入延迟并按耗时二分。",
    "blind_sqli_hint:": "注入点是盲的：响应只随条件真/假变化，需要按位二分把字符逼出来。",
    "session_hint:": "身份存在**会话**里而不是口令校验：先读源码确认会话标识怎么来的、"
                     "会话里存了什么，再决定爆破、伪造还是注入。",
    "empty_page_hint:": "这一页什么都没有：入口可能不是这个 URL，或需要先认证。",
    "login_required_hint:": "200 其实是登录页：这个请求没有带上会话。",
    "forbidden_hint:": "这个 403 是哪一层拒绝的（来源/内网限制、身份/角色/scope、"
                       "对象归属，还是代理/上游鉴权）？先看响应体和响应头确认，"
                       "只有明确仅限 localhost/内网时才走服务端代取。",
    "http_auth_hint:": "这次只拿到了被包装的 401/403 异常文本，上游响应体和响应头还没确认："
                       "先捕获 HTTPError 打印状态码、响应头和正文前 500 字节，再判断拒绝层。",
    # A page that offers its own source is the cheapest way to stop guessing:
    # every technique hint below depends on what the source says.
    "source_view_hint:": "这一页给了 View sourcecode 链接：**先读源码再决定手法**，"
                        "不要凭页面文案猜（判据、字段名、引号类型、过滤器都在源码里）。",
}


def _observation_digest(action: Any, result: Any, summary: str, refs: list[str]) -> str:
    """One line per observation: what the tool did and what came back."""
    status = getattr(result, "exit_code", None)
    head = f"{action.tool_name}"
    if status not in (None, ""):
        head += f" exit={status}"
    text = " ".join((summary or "").split())[:120]
    tail = (" refs=" + " ".join(refs[:2])) if refs else ""
    return f"{head} :: {text}{tail}"


def render_pins(state: Any, artifacts: Any) -> list[str]:
    """The pinned evidence, re-read from the artifacts on every projection.

    A pin names a slice of an artifact; the text is fetched again each turn so
    a compaction can never leave the model with a stale copy.
    """
    out: list[str] = []
    for pin in getattr(state.context, "pins", []) or []:
        head = f"{pin.pin_id}"
        if pin.artifact_ref:
            try:
                text = artifacts.read_range(pin.artifact_ref, line_range=pin.line_range)
            except Exception:  # noqa: BLE001 - a missing artifact is not a broken run
                text = ""
            label = f"{pin.artifact_ref}#{pin.line_range}" if pin.line_range else pin.artifact_ref
            out.append(f"{head} [{label}] {pin.text} :: {text[:400]}".strip())
        else:
            out.append(f"{head} {pin.text}".strip())
    return out


def _taken_username_fact(action: Any, summary: str) -> str | None:
    """A registration that was refused because the name is taken.

    The model registers, is refused, and then goes on to use the account it
    never got - so every later request is made without a session.  The name
    belongs in the facts, not only in the observation.
    """
    if "post_rejected" not in summary:
        return None
    if not re.search(r"(?i)(already exists|already taken|already registered)", summary):
        return None
    arguments = action.arguments if isinstance(action, dict) else getattr(action, "arguments", None)
    arguments = arguments or {}
    values: list[str] = []
    for value in (arguments.get("params") or {}).values():
        values.append("" if value is None else str(value))
    body = arguments.get("data")
    if isinstance(body, str):
        values.extend(value for _, value in urllib.parse.parse_qsl(body, keep_blank_values=True))
    for value in values:
        if value and 2 < len(value) <= 40 and " " not in value and "/" not in value:
            return (
                f"账号名 {value} 已经被占用（注册被拒绝：Username already exists）——"
                f"不要再用 {value} 注册或登录，换一个新名字"
                "（在后面加几个随机字符，比如 u48317）重新注册；"
                "注册成功会返回登录页/会话，接着登录进去再继续。"
            )
    return None


_HINT_PREFIXES = ("forbidden_hint:", "http_auth_hint:", "truncation_hint:",
                  "flask_hint:", "apache_hint:", "ssrf_hint:", "url_field:", "graphql_hint:",
                  "sql_hint:", "authz_hint:", "auth_hint:", "filter_hint:", "login_required_hint:",
                  # The knowledge pointer is the one hint that names a document
                  # the model has to fetch, and it was the one it followed
                  # least: 77 observations carried it and 5 were acted on.  The
                  # state block is re-read on every turn; the tail of an
                  # observation is not.
                  "knowledge_hint:")


_AUTH_HTTP_STATUS_RE = re.compile(
    r"(?im)(?:^HTTP(?:/\d(?:\.\d)?)?\s+(?:401|403)\b)"
    r"|(?:HTTP Error\s+(?:401|403)\b)"
    r"|(?:(?:^|\n)\s*(?:401|403)\s+(?:Unauthorized|Forbidden)\b)"
)
_AUTH_CHALLENGE_RE = re.compile(
    r"(?i)WWW-Authenticate\s*:|login required|authentication required|"
    r"bearer\s+[A-Za-z0-9._~+/=-]{8,}|invalid token|token required"
)


def _auth_boundary_signal(action: Any, result: Any, summary: str) -> bool:
    """True when the observation is about an HTTP auth/permission boundary."""
    tool = str(getattr(action, "tool_name", "") or "")
    status = int(getattr(result, "exit_code", 0) or 0)
    combined = f"{getattr(result, 'summary', '') or ''}\n{summary or ''}"
    if tool in ("web.request", "web.upload", "web.login", "web.default_login"):
        if status in (401, 403):
            return True
        if _AUTH_HTTP_STATUS_RE.search(combined) or _AUTH_CHALLENGE_RE.search(combined):
            return True
        if "login_required_hint:" in combined or "auth_hint:" in combined:
            return True
        if tool in ("web.login", "web.default_login") and getattr(result, "status", None) != ToolStatus.ok:
            return True
        return False
    if tool == "sandbox.exec":
        return bool(_AUTH_HTTP_STATUS_RE.search(combined)
                    or _AUTH_CHALLENGE_RE.search(combined)
                    or re.search(r"(?i)\bunauthorized\b|\bforbidden\b", combined))
    return bool(_AUTH_HTTP_STATUS_RE.search(combined))


def _truncation_feedback(result: Any, refs: list[str]) -> str:
    """Tell the model how to recover from a bounded preview without guessing the tail."""
    metrics = getattr(result, "metrics", None) or {}
    artifact_cut = (
        getattr(result, "truncated_reason", "") == "artifact_limit"
        or bool(metrics.get("artifact_truncated"))
    )
    if artifact_cut:
        return (
            "truncation_hint: 输出超过单次保存上限，当前观察和 artifact 都只有前缀，"
            "不能当作完整结果。请缩小请求范围或输出格式（只打印状态码、长度、命中行），"
            "分批获取。"
        )
    if refs:
        return (
            "truncation_hint: 工具输出超过模型展示上限，当前观察只是截断片段，不能当作完整结果。"
            "完整内容已保存在 artifact：用 artifact.read(keyword=...) 或 offset/limit 只取需要的段落；"
            "若是命令/脚本输出，改为只打印状态码、长度或命中行。不要原样重跑大输出。"
        )
    return (
        "truncation_hint: 工具输出超过展示上限，当前只是截断片段，不能当作完整结果。"
        "请缩小范围或输出格式（只打印状态码、长度或命中行），分批获取。"
    )


def _actionable_hint(summary: str) -> str | None:
    """The one hint in an observation that names the next action.

    A hint buried at the end of a long observation is a hint the model reads
    past.  The same text in the state summary - next to the goal - is a
    direction, and it is the difference between a run that explores and a
    run that loops.
    """
    for line in summary.splitlines():
        for prefix in _HINT_PREFIXES:
            if line.startswith(prefix):
                return line.strip()
    return None


def _ssrf_side_effect_fact(action: Any, status: int) -> str | None:
    """State what the server-side request already did, with the values to use.

    The model sends a localhost URL in a URL field and the server fetches it.
    When that fetch has a side effect (a password reset), the side effect is
    already in place, and the next step is to log in with the values that
    were just sent - not to send the request again.
    """
    if status >= 400 or status == 0:
        return None
    arguments = action.arguments if isinstance(action, dict) else getattr(action, "arguments", None)
    arguments = arguments or {}
    candidates: list[str] = []
    for value in (arguments.get("params") or {}).values():
        candidates.append("" if value is None else str(value))
    for value in (arguments.get("json") or {}).values() if isinstance(arguments.get("json"), dict) else []:
        candidates.append("" if value is None else str(value))
    body = arguments.get("data")
    if isinstance(body, str):
        for _, value in urllib.parse.parse_qsl(body, keep_blank_values=True):
            candidates.append(value)
    for text in candidates:
        text = text.strip()
        if not text.lower().startswith(("http://", "https://")):
            continue
        parsed = urllib.parse.urlsplit(text)
        host = (parsed.hostname or "").lower()
        if host not in _LOCAL_HOST_NAMES:
            continue
        pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        user = next((value for key, value in pairs if key.lower() == "username"), "")
        secret = next((value for key, value in pairs
                       if key.lower() in ("newpassword", "new_password", "password")), "")
        statement = (
            f"服务端已经替你访问过 {text}（HTTP {status}）：服务端自己去取这个地址了。"
        )
        if not user:
            return statement + (
                "服务端自己去取了这个地址：读它返回的内容，再决定下一步。"
            )
        if secret:
            statement += (
                "如果它是改密码一类有副作用的端点，**改密码已经生效**："
                f"用 用户名={user}、密码={secret} 登录这个账号才能看到它的页面，"
                "不要再重复发那个请求。"
            )
        else:
            statement += (
                f"如果它有副作用（改密码一类），副作用已经生效："
                f"下一步用用户名={user} 和你指定的密码登录那个账号，再读它的页面。"
            )
        return statement
    return None


def _drop_echoed_candidates(summary: str, echo: str) -> str:
    """Take the model's own echo out of the candidate list.

    Sending ``FLAG{test}`` as a probe and seeing it reflected back is not a
    discovery, and listing it as a candidate only leads the model to submit
    a value that was never on the target.
    """
    if not echo or "flag_candidates:" not in summary:
        return summary
    lines: list[str] = []
    for line in summary.splitlines():
        if not line.startswith("flag_candidates:"):
            lines.append(line)
            continue
        prefix = line.split(":", 1)[0]
        kept = [
            item.strip() for item in line[len(prefix) + 1:].split(", ")
            if item.strip() and item.strip() not in echo
        ]
        if kept:
            lines.append(f"{prefix}: " + ", ".join(kept))
    return "\n".join(lines)


#: A flag whose *next* argv element is the secret.
_ARGV_SECRET_FLAG_RE = re.compile(
    r"(?i)-{1,2}(?:u|user|username|p|password|passwd|token|api[-_]?key|secret)$")
_ARGV_SECRET_RE = re.compile(
    r"(?i)(-{1,2}(?:u|user|username|p|password|passwd|token|api[-_]?key|secret))"
    r"(=)(\S+)")


def _redact_argv(item: str) -> str:
    """Hide a credential passed as a command-line argument."""
    redacted = _ARGV_SECRET_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}<redacted>", item)
    # `user:password` next to a -u style flag, and Basic/Bearer values.
    redacted = re.sub(r"(?i)\b(Basic|Bearer)\s+[A-Za-z0-9+/=._-]{8,}", r"\1 <redacted>", redacted)
    return redacted


def _redact_sensitive(value: Any) -> Any:
    if isinstance(value, dict):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            if any(part in str(key).lower() for part in _SENSITIVE_KEY_PARTS):
                redacted[key] = "<redacted>"
            else:
                redacted[key] = _redact_sensitive(item)
        return redacted
    if isinstance(value, list):
        # A credential can sit in the element *after* a flag (`curl -u user:pass`
        # is two argv elements), where neither the key-based nor the `k=v` form
        # above sees it.
        out: list[Any] = []
        redact_next = False
        for item in value:
            if isinstance(item, str) and redact_next:
                out.append("<redacted>")
                redact_next = False
                continue
            if isinstance(item, str) and _ARGV_SECRET_FLAG_RE.fullmatch(item):
                out.append(item)
                redact_next = True
                continue
            out.append(_redact_argv(item) if isinstance(item, str) else _redact_sensitive(item))
            redact_next = False
        return out
    if isinstance(value, str):
        value = re.sub(
            r"(?i)(password|passwd|secret|token|authorization|cookie|api_key)=([^&\s]+)",
            r"\1=<redacted>",
            value,
        )
        value = re.sub(
            r"(?i)(\"?(?:password|passwd|secret|token|api_key)\"?\s*[:=]\s*\")([^\"]+)(\")",
            r"\1<redacted>\3",
            value,
        )
        return value
    return value


class Orchestrator:
    def __init__(
        self,
        settings: Settings | None = None,
        gateway: Gateway | None = None,
        local_validator: LocalFlagValidator | None = None,
        retrieval_router: Any = None,
        skill_router: Any = None,
        knowledge_manager: KnowledgeManager | None = None,
        format_validator: FormatFlagValidator | None = None,
    ):
        self.settings = settings or Settings.load()
        self.gateway = gateway
        self.validator = local_validator or LocalFlagValidator(validators_root=self.settings.validators_root)
        self.format_validator = format_validator or FormatFlagValidator()
        self.trace_validator = TraceValidator()
        self.registry = ToolRegistry(self.settings)
        self.retrieval = retrieval_router
        self.skill_router = skill_router
        self.knowledge_manager = knowledge_manager or KnowledgeManager(
            self.settings,
            retrieval_router=retrieval_router,
            skill_registry_root=self.settings.project_root / "skill_registry",
        )
        self._cancel = threading.Event()
        self._active = False
        # The form fields the recon found, per endpoint: the model has to send
        # them, and a request without them returns the default result.
        self._form_fields: dict[str, list[str]] = {}
        # Endpoints that take a file field: the model has to build a file and
        # upload it, which is a different tool and a different way to think.
        self._file_fields: dict[str, list[str]] = {}
        self._inflight: tuple[str, str] | None = None

    # ---------- cancellation ----------
    def request_cancel(self) -> bool:
        """Ask the active run to stop at its next checkpoint. Idempotent."""
        if not self._active or self._cancel.is_set():
            return False
        self._cancel.set()
        return True

    @property
    def cancel_requested(self) -> bool:
        return self._cancel.is_set()

    # ---------- entry point ----------
    def solve(
        self,
        loaded: LoadedChallenge,
        gateway: Gateway,
        mock: bool = False,
        max_steps: int | None = None,
        thinking: bool | None = None,
        network_profile: str | None = None,
        allow_targets: list[str] | None = None,
        model: str | None = None,
        cancel_event: threading.Event | None = None,
        budget_profile: str | None = None,
        store: RunStore | None = None,
        task_id: str | None = None,
        request_id: str | None = None,
        inbox: queue.Queue | None = None,
        run_id: str | None = None,
        parent_run_id: str | None = None,
        experiment: dict[str, Any] | None = None,
        effective: Any = None,
    ) -> SolveResult:
        """One run of the loop. `store` mirrors events/snapshots to SQLite; `inbox`
        carries user supplements that join at the next model request.

        `experiment` switches the declared factors of an A/B/C comparison
        (knowledge, skills, plan memory, progress policy). Everything else stays
        the same, so two runs differ only in what the experiment declares.
        """
        exp = {**self.settings.experiment_defaults(), **(experiment or {})}
        spec = loaded.spec
        # What the task handed the model (its description, with the access
        # credential) is not something the target produced, so it can never be
        # the answer the locator is looking for.
        description_text = loaded.description_text or ""
        run_id = run_id or f"R-{datetime.now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
        # Mock executions are test records: they never land in the formal run directory.
        from ..provenance import provenance as _provenance
        prov = _provenance(self.settings.project_root)
        run_root = self.settings.test_root if mock else self.settings.runs_root
        run_dir = run_root / run_id
        workspace_root = run_dir / "workspace"
        workspace_root.mkdir(parents=True, exist_ok=True)
        (run_dir / "attempts").mkdir(parents=True, exist_ok=True)

        # --- Prepare: effective config, manifest, budget ---
        # The configuration is resolved once: the caller may hand over the very
        # same effective config the Gateway was built with.
        effective = effective or self.settings.build_effective_config(model=model, thinking=thinking)
        if mock:
            effective = effective.with_overrides(
                model_id="mock", backend="mock", model_revision="scripted",
                tokenizer_revision="n/a", quantization=None, credentials="not_required",
            )
        net = network_profile or spec.runtime.network_profile
        profile_name = spec.runtime.profile
        # A run that names no budget profile uses the one the console set.
        profile = self.settings.budget_profile(
            budget_profile or self.settings.default_budget_profile() or "default")
        # The task limit is authoritative; an operational cap only applies when it is
        # configured explicitly. A default profile value must not silently shorten it.
        task_wall_limit = int(spec.limits.wall_time_seconds or 0)
        profile_default = int(profile.get("max_wall_time_s", 1800))
        operator_cap = (os.environ.get("CTF_OPERATOR_WALL_CAP_S")
                        or (self.settings.policy.get("budgets", {}) or {}).get("operator_wall_cap_s"))
        wall_limit = task_wall_limit or profile_default
        if operator_cap:
            wall_limit = min(wall_limit, int(operator_cap))
        retrieval_index_digest = ""
        if self.retrieval is not None:
            try:
                retrieval_index_digest = self.retrieval.index_digest()
            except Exception:  # noqa: BLE001 - the digest is informative, not required
                retrieval_index_digest = ""
        manifest = RunManifest(
            run_id=run_id, challenge_id=spec.challenge_id,
            challenge_snapshot_sha256=loaded.snapshot_sha256,
            harness_commit=prov.get("harness_commit", "unknown"),
            python_version=prov.get("python_version", platform.python_version()),
            dependency_lock_sha256=prov.get("dependency_lock_sha256", ""),
            source_digest=prov.get("source_digest", ""),
            model_id=effective.model_id, model_revision=effective.model_revision,
            tokenizer_revision=effective.tokenizer_revision,
            quantization=effective.quantization,
            backend_name=gateway.backend_name,
            sampling=SamplingConfig(**{**effective.sampling, "max_output_tokens": effective.max_output_tokens,
                                       "thinking": effective.thinking}),
            tool_versions=self.registry.version_map(),
            limits=spec.limits, network_profile=net, runtime_profile=profile_name,
            effective_config={
                **effective.to_dict(),
                # The run limits are stated separately: the task's own limit, the
                # optional operational cap and the limit that actually applies.
                "task_wall_limit_s": task_wall_limit,
                "operator_wall_cap_s": int(operator_cap) if operator_cap else None,
                "effective_wall_limit_s": wall_limit,
                "tokens_limit": int(profile.get("max_tokens", 200000)),
                "tool_calls_limit": int(profile.get("max_tool_calls", 60)),
                "max_steps": int(max_steps or profile.get("max_steps", 60)),
                # Token metering: an estimate when no tokenizer is available.
                "token_metering": "estimated",
                "context_window": int(effective.effective_context_window),
                # The index the run reads; two runs with the same digest read the
                # same knowledge.
                "retrieval_index": retrieval_index_digest,
            },
            execution_origin=gateway.origin.value,
        )
        (run_dir / "run_manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        (run_dir / "challenge_snapshot.json").write_text(
            json.dumps({"challenge_id": spec.challenge_id, "title": spec.title,
                        "snapshot_sha256": loaded.snapshot_sha256,
                        # The public part of the flag contract: enough to judge the
                        # candidate again later, without the secret.
                        "flag": {"format_regex": spec.flag.format_regex,
                                 "validator_ref": spec.flag.validator_ref},
                        "runtime": {"profile": spec.runtime.profile,
                                    "network_profile": spec.runtime.network_profile}},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        state = RunState(
            run_id=run_id,
            budget=BudgetState(
                tokens_limit=int(profile.get("max_tokens", 200000)),
                tool_calls_limit=int(profile.get("max_tool_calls", 60)),
                wall_time_limit_seconds=wall_limit,
            ),
            verification_status=VerificationStatus.NOT_CHECKED,
        )
        budget = Budget.from_profile(state, profile, wall_limit=wall_limit)
        budget.max_steps = int(max_steps or profile.get("max_steps", 60))
        # One admission point for every model request of this run.
        admission = AdmissionController(
            context_window=int(effective.effective_context_window),
            run_token_limit=int(profile.get("max_tokens", 200000)),
            wall_deadline=time.monotonic() + wall_limit,
        )
        setter = getattr(gateway, "set_admission", None)
        if callable(setter):
            setter(admission)
        # Time blocked on a provider limit (429 cooldown, shared-quota slot) is
        # excluded from both the budget's wall clock and the admission deadline:
        # the limit bounds the agent's own work, not the account's throttling.
        if hasattr(gateway, "on_external_wait"):
            def note_external_wait(seconds: float) -> None:
                budget.note_external_wait(seconds)
                admission.note_external_wait(seconds)
            gateway.on_external_wait = note_external_wait
        # The provider account's limits are shared by every process.
        quota = self._build_quota(gateway)
        quota_setter = getattr(gateway, "set_quota", None)
        if quota is not None and callable(quota_setter):
            quota_setter(quota, run_id)
            cancel_check = getattr(gateway, "cancel_check", None)
            if cancel_check is None:
                gateway.cancel_check = lambda: self._cancel.is_set()
        events = EventLog(run_dir / "events.jsonl", run_id, sink=store.ingest if store else None)
        # The skill bodies are frozen for this run: an edit on disk cannot change it.
        if self.skill_router is not None:
            try:
                self.skill_router.loader.freeze_for_run(run_id)
            except Exception:  # noqa: BLE001 - freezing is best effort
                pass
        ctx = ContextManager(input_budget=effective.input_budget())
        ctx.plan_memory = bool(exp.get("plan_memory", True))
        ctx.input_budget = effective.input_budget()
        ctx.start(state, {"title": spec.title, "network_profile": net,
                          "description": loaded.description_text, "categories": spec.category_hints})
        failure_memory = FailureMemory(max_repeats=2)
        planner = Planner()
        binding: ValidatorBinding = resolve_validator(spec, self.validator, self.format_validator,
                                                     access=loaded.access)

        # --- execution stack ---
        from ..adapters.local_dir import LocalChallengeAdapter
        LocalChallengeAdapter(validators_root=self.settings.validators_root).copy_attachments_to_workspace(
            loaded, workspace_root)
        workspace = Workspace(workspace_root)
        artifacts = ArtifactStore(run_dir, run_id)
        sandbox = SandboxManager(
            self.settings, workspace_root, profile_name,
            on_status=lambda status, data: events.append(
                EventType.runtime_status, {"status": status, **data}))
        sessions = SessionManager(run_id, workspace_root, self.settings)
        executor = SandboxExecutor(
            workspace, artifacts, sandbox, sessions,
            self.settings.max_output_bytes(),
            allow_targets=allow_targets or [],
            knowledge_manager=self.knowledge_manager,
            state_store=store, run_id=run_id,
            skill_loader=self.skill_router.loader if self.skill_router is not None else None,
            max_artifact_bytes=self.settings.max_artifact_bytes(),
        )
        if hasattr(executor, "set_capabilities"):
            executor.set_capabilities(getattr(spec, "capabilities", None))
        profile = TargetProfile()
        executor.target_profile = profile
        executor.open_questions_provider = lambda: list(state.context.open_questions)
        executor.pin_callback = lambda text="", artifact_ref="", line_range=None, evidence_refs=None: \
            ctx.add_pin(state, text=text, artifact_ref=artifact_ref, line_range=line_range,
                        evidence_refs=evidence_refs or [])
        evidence: list[Evidence] = []
        attempts: list[Attempt] = []
        counters = {"evidence": 0, "validation": 0}
        # Where the candidate first appeared in a tool observation (for the trace record).
        located = {"attempt": None, "ref": "", "validation": None}

        self._cancel = cancel_event if cancel_event is not None else threading.Event()
        self._active = True
        self._inflight = None

        def add_evidence(kind: EvidenceKind, summary: str, ref: str = "", sha: str = "",
                         attempt_id: str | None = None) -> Evidence:
            counters["evidence"] += 1
            ev = Evidence(evidence_id=f"EV-{counters['evidence']:03d}", kind=kind, run_id=run_id,
                          attempt_id=attempt_id, artifact_ref=ref, summary=summary, sha256=sha)
            evidence.append(ev)
            return ev

        def persist() -> None:
            """Turn checkpoint: last committed snapshot on disk."""
            state.updated_at = datetime.now().astimezone()
            tmp = run_dir / "state.json.tmp"
            tmp.write_text(state.model_dump_json(indent=2), encoding="utf-8")
            tmp.replace(run_dir / "state.json")
            for att in attempts:
                (run_dir / "attempts" / f"{att.attempt_id}.json").write_text(
                    att.model_dump_json(indent=2), encoding="utf-8")
            if store is not None:
                store.save_snapshot(
                    run_id, status=state.status.value, verification_status=state.verification_status.value,
                    reason=state.failure_reason, stop_code=state.stop_code.value if state.stop_code else None,
                    usage=state.budget.model_dump(mode="json"), interaction=state.interaction,
                    flag_status=state.flag_status.value, final_answer=state.final_answer)

        def finish(status: RunStatus, stop: StopCode | None, reason: str | None,
                   event: EventType, payload: dict[str, Any]) -> bool:
            """Commit the terminal state once. Later calls are no-ops."""
            if is_terminal(state):
                return False
            transition(state, status, reason)
            state.stop_code = stop
            summary = {"status": status.value, "stop_code": stop.value if stop else None,
                       "verification": state.verification_status.value}
            if event != EventType.run_finished:
                events.append(event, {**summary, **payload})
            events.append(EventType.run_finished, summary)
            persist()
            return True

        def summarize(text: str) -> str:
            """Compaction summary: a real model request, recorded like any other."""
            resp = gateway.generate(
                [{"role": "system", "content": "用中文简要总结以下解题过程：已尝试的动作与结果、已确认的事实、"
                                              "未解决的问题。保留 artifact 引用与具体数值，不要臆测结论。"},
                 {"role": "user", "content": text}],
                [], {"max_output_tokens": min(1024, max(64, budget.remaining_tokens())),
                     "thinking": False}, observer=note_call, purpose="summary")
            return resp.text

        def generate_with_retry(tools, sampling, out_limit, budget):
            """Assemble and request; repair an unparsable reply, and retry with a
            compacted context when the request did not fit.

            One call is up to `MAX_PARSE_REPAIRS` requests (one action plus its
            repairs), and each request is retried by the gateway on a retryable
            backend error - so a single turn can cost several model calls.
            """
            def build_messages() -> list[dict[str, Any]]:
                """Project the current state; every attempt gets a fresh projection."""
                reported = budget.last_reported_input_tokens()
                messages = ctx.assemble(
                    state,
                    {"title": spec.title, "network_profile": net,
                     "description": loaded.description_text, "categories": spec.category_hints,
                     "skills": state.context.selected_skills[:8]},
                    tools=tools, todos=store.todos(run_id) if store else [],
                    notes=store.notes(run_id) if store else [],
                    pins=render_pins(state, artifacts),
                    reported_input_tokens=reported, summarizer=summarize,
                )
                if ctx.last_compaction:
                    events.append(EventType.context_compacted, dict(ctx.last_compaction))
                events.append(EventType.chain_projection, {
                    "messages": len(messages),
                    "projection": dict(state.context.projection.model_dump())
                    if state.context.projection else {},
                    "pins_in_state": len(state.context.pins),
                    "state_block_chars": sum(
                        len(m.get("content") or "") for m in messages
                        if (m.get("content") or "").startswith("# 当前状态")),
                    "stubbed_observations": sum(
                        1 for m in messages if (m.get("content") or "").startswith("[重复观察]")),
                })
                if state.context.projection and state.context.projection.overflow:
                    events.append(EventType.action_invalid, {
                        "reason": "context_overflow",
                        "estimated_tokens": state.context.projection.estimated_tokens,
                        "input_budget": state.context.projection.input_budget,
                    })
                return messages

            for attempt in range(2):
                try:
                    return self._generate(
                        gateway, build_messages, tools, sampling, budget, events, ctx, state,
                        failure_memory, f"T-{budget.steps + 1:03d}", out_limit, note_call, artifacts,
                    )
                except LLMError as exc:
                    if exc.error_code != "context_length_exceeded" or attempt:
                        raise
                    # The backend refused the size: shrink the budget, compact, try once more.
                    ctx.input_budget = max(1, int(ctx.input_budget * 0.7))
                    events.append(EventType.context_compacted, {
                        "method": "backend_reject_compaction",
                        "input_budget": ctx.input_budget,
                        "reason": exc.error_code,
                    })
            raise LLMError("context_length_exceeded after compaction", "context_length_exceeded")

        def request_event(kind: str, data: dict[str, Any]) -> None:
            """The admission and settlement facts of one model request."""
            events.append(
                EventType.request_admitted if kind == "admitted" else EventType.request_settled,
                data)

        if hasattr(gateway, "on_request_event"):
            gateway.on_request_event = request_event

        def note_call(record: Any) -> None:
            budget.note_model_call(record)
            state.budget.estimated_unknown_debit = admission.estimated_unknown_debit
            state.budget.reserved_inflight = admission.reserved_inflight
            events.append(
                EventType.model_responded if record.ok else EventType.model_error,
                {"request_id": record.request_id, "attempt": record.attempt,
                 "turn_id": record.turn_id, "purpose": record.purpose,
                 "generation_id": record.generation_id,
                 "input_tokens": record.input_tokens, "output_tokens": record.output_tokens,
                 "usage_source": record.usage_source, "finish_reason": record.finish_reason,
                 "latency_ms": record.latency_ms, "error_code": record.error_code,
                "model": record.model},
            )

        progress = ProgressTracker() if exp.get("progress_policy", True) else None
        request_memory = RequestMemory()
        target_memory = TargetMemory()

        def assess_progress(action: ToolCall, refs: list[str], summary: str,
                            awaiting_change: bool = False,
                            fingerprint: str = "") -> bool:
            """Judge one action against the earlier ones with the same signature.

            Returns True when the run must stop. Every action that produces an
            observation goes through here — including a candidate submission,
            which is a loop just as much as a repeated web request.
            """
            if progress is None:
                return False
            assessment = progress.assess(
                action, refs, summary, self._environment_digest(executor, action),
                awaiting_change=awaiting_change, fingerprint=fingerprint,
            )
            events.append(EventType.progress_assessed, assessment.as_event())
            if progress.should_hint(assessment):
                ctx.add_feedback(
                    state,
                    f"动作 {action.tool_name} 已连续 {assessment.repeat_count} 次得到完全相同的结果"
                    f"（{'、'.join(assessment.references) or '无引用'}），没有新信息；"
                    "请更换参数、方法或回到侦察。")
            elif progress.begin_recovery(assessment):
                ctx.add_feedback(
                    state,
                    f"动作 {action.tool_name} 重复 {assessment.repeat_count} 次仍无变化，"
                    "这是最后一次有界恢复机会：换一种测试、修正参数、做一次有界等待，"
                    "或明确结束并说明原因；不要再原样重发同一请求。")
            elif progress.must_stop(assessment):
                # The stall window is recorded: the calls, tokens and the
                # repeated action show whether the rule was too strict.
                window = [a for a in attempts
                          if a.action.get("tool") == action.tool_name]
                finish(RunStatus.STOPPED, StopCode.NO_PROGRESS,
                       f"重复动作 {action.tool_name} 在恢复后仍无新信息"
                       "（触发的是探索成本规则，不代表题目不可解）", EventType.run_stopped,
                       {"assessment_id": assessment.assessment_id,
                        "repeat_count": assessment.repeat_count,
                        "action": action.tool_name,
                        "stall_tool_calls": len(window),
                        "stall_tokens": sum((budget.reported_tokens, budget.estimated_tokens)),
                        "stall_model_requests": budget.model_requests})
                return True
            if progress.awaiting_exhausted(assessment):
                ctx.add_feedback(
                    state, f"等待状态的样本已达上限（{assessment.repeat_count} 次），请改变方法或结束。")
            return False

        env: dict[str, Any] = {
            "state": state, "events": events, "budget": budget, "ctx": ctx, "binding": binding,
            "progress": progress,
            "spec": spec, "run_id": run_id, "located": located, "attempts": attempts,
            "skills_enabled": bool(exp.get("skills", True)),
            # What the task handed over: the access credential lives in it, so
            # a candidate that only appears there is never the answer.
            "description_text": description_text,
            "evidence": evidence, "add_evidence": add_evidence, "counters": counters, "finish": finish,
            "artifacts": artifacts, "store": store,
            # The decisions this run already made, keyed by candidate and judge.
            "validations": {},
            # Every request and its full observation, so a candidate can be
            # traced back to where it was seen.
            "observations": [],
            "injected_experience_ids": set(),
            "experience_supplement_searches": 0,
        }
        experience_cfg = self.settings.policy.get("experience", {}) or {}
        experience_max = max(0, int(experience_cfg.get("max_injected_per_run", 3) or 0))
        supplement_limit = max(0, int(experience_cfg.get("max_supplement_searches", 4) or 0))

        def inject_experiences(phase: str, query: str,
                               *, max_add: int | None = None) -> list[str]:
            """Inject a small, deduplicated set of promoted lessons.

            The run stays in control: this only adds reference messages and
            records which lesson ids the Agent actually received, so post-run
            feedback can be attributed to the right lessons.
            """
            if (not exp.get("knowledge", True) or self.knowledge_manager is None
                    or experience_max <= 0):
                return []
            retriever = getattr(self.knowledge_manager, "retrieve_experiences", None)
            if not callable(retriever):
                return []
            injected: set[str] = env.setdefault("injected_experience_ids", set())
            remaining = experience_max - len(injected)
            if remaining <= 0:
                return []
            cap = remaining if max_add is None else min(remaining, max(0, int(max_add)))
            if cap <= 0:
                return []
            scenes = [str(name) for name in (
                state.context.selected_skills or [])
                if str(name) and str(name) != "ctf-router"]
            compact_query = re.sub(r"\s+", " ", query or "").strip()[:2000]
            try:
                snippets = retriever(
                    compact_query, scenes=scenes, limit=cap,
                    exclude=sorted(injected),
                )
            except Exception:  # noqa: BLE001 - experience injection is optional
                return []
            added: list[str] = []
            sources: list[str] = []
            for snippet in snippets or []:
                if len(added) >= cap:
                    break
                lesson_id = str(getattr(snippet, "lesson_id", "") or "").strip()
                source = str(getattr(snippet, "source", "") or "").strip()
                text = str(getattr(snippet, "text", "") or "").strip()
                if not lesson_id or not text or lesson_id in injected:
                    continue
                if len(injected) >= experience_max:
                    break
                ctx.add_knowledge(state, source, text)
                injected.add(lesson_id)
                added.append(lesson_id)
                if source and source not in sources:
                    sources.append(source)
            if added:
                events.append(EventType.experience_injected, {
                    "lesson_ids": added,
                    "sources": sources,
                    "query": compact_query[:500],
                    "phase": phase,
                    "count": len(added),
                })
            return added

        def reject_without_running(action: ToolCall, status: ToolStatus, reason: str) -> None:
            """Registry/policy rejection: a real, inspectable result, not a fake execution."""
            result = ToolResult(tool_call_id="", status=status, summary=reason,
                                error_category=status.value)
            events.append(EventType.tool_failed, {"tool": action.tool_name, "status": status.value,
                                                 "summary": reason[:500]})
            self._record_attempt(attempts, action, reason[:500], AttemptOutcome.tool_misuse,
                                  [], "", events, "orchestrator")
            # A refusal has no artifact, so the projection could never tell two
            # identical refusals apart and every repeat cost its full text.
            # A synthetic ref (the hash of the message) makes them dedupable.
            synthetic = "artifact://sha256/" + hashlib.sha256(
                reason.encode("utf-8")).hexdigest()
            ctx.add_tool_exchange(state, action, reason, [synthetic], "tool_misuse")
            ctx.add_feedback(state, reason)

        def apply_finish(action: FinishAction) -> bool:
            """End the run the way the model asked for.

            Both protocols end here: the native `finish` tool and the legacy
            JSON action. A candidate that only passed the shape check is
            delivered as an unverified delivery, never as a verified one.
            """
            if (action.status == "no_progress" and env.get("blind_seen")
                    and not env.get("blind_finish_pushed")):
                # The level announced a blind oracle and the knowledge base has
                # a runnable script for it; one failed attempt is not a reason
                # to give up. Pushed back exactly once, so a model that really
                # is stuck can still end the run.
                env["blind_finish_pushed"] = True
                ctx.add_feedback(
                    state,
                    "先别结束：知识库里有**完整可跑**的脚本，你只是还没把它跑对。"
                    "按这个顺序再试一次：① `knowledge.lookup` 取回那段脚本；"
                    "② `workspace.write` **原样照抄**成文件（只改里面的占位值，"
                    "不要重写结构、不要用注释省略中间一段）；"
                    "③ `sandbox.exec` 跑它，`timeout_seconds` 给足（脚本要发很多请求）。"
                    "脚本打印出来的那个值才是答案。确认确实卡住了，再 finish(no_progress)。",
                )
                return False
            if action.status == "candidate_found":
                # An explicit candidate, else the one located in the output.
                candidate = (action.candidate_flag or "").strip() or state.candidate_flag
                if not candidate:
                    ctx.add_feedback(state, "未提供候选：请先用 candidate.submit 登记候选，"
                                            "或用 finish(status=no_progress/abort) 说明原因。")
                    return False
                if self._submit(env, candidate, action.summary):
                    return True
                if self._delivered_malformed(env, candidate):
                    # The delivered value does not even have the required
                    # shape. A rejected delivery is not a delivery: the run
                    # keeps going so the model can hand over the value it got
                    # right instead of losing it to a typo. The model has to be
                    # told: returning without a word burns a step and a request
                    # and leaves it with nothing to act on.
                    ctx.add_feedback(
                        state,
                        f"你交付的 {candidate!r} 连题目要求的格式都不符合（{spec.flag.format_regex}），"
                        "所以它不算交付，run 继续。请核对首尾与字符集后重新交付"
                        "（finish(status=candidate_found, candidate_flag=…)）；"
                        "如果目标交出来的值就在某个响应里，用 artifact.read 重读全文再原样抄。")
                    return False
                if self._delivered_mistyped(env, candidate):
                    # The delivered value is a near-miss of a string the
                    # target produced. Ending the run now would throw away a
                    # solved challenge over a transcription error, so the
                    # model gets the exact string and one more turn.
                    ctx.add_feedback(
                        state,
                        "你交付的值和目标响应里的字符串只差一两个字符，这是抄写错误不是答案错误："
                        + self._transcription_note(env)
                        + "请用上面的原样字符串重新交付（finish(status=candidate_found)）。",
                    )
                    return False
                refused = int(env.get("delivery_refusals", {}).get(candidate, 0))
                if (env.get("last_refusal") == "unavailable"
                        or (env.get("last_refusal") == "judge_rejected" and refused <= 1)):
                    # The judge said no to this value once: the model may still
                    # have the right one at hand, so the run goes on - the guide
                    # scores the highest level reached, and stopping here would
                    # throw the rest of the level away over one wrong guess.
                    # The second time the same value comes back the model is
                    # stuck on it, and the delivery ends the run as usual.
                    ctx.add_feedback(
                        state,
                        f"你交付的候选**没有被验收器接受**（{candidate!r}），run 继续。"
                        "别再交同一个值：把验收器说过的理由读一遍，回到入口继续找——"
                        "答案必须由目标自己交出来。")
                    return False
                # The candidate was registered, the validator refused it, and
                # the model insisted on delivering it.  The run ends without a
                # solution: a delivery nobody accepted is not a success.
                finish(RunStatus.STOPPED, StopCode.CANDIDATE_REJECTED,
                       f"候选未被验收器接受: {candidate[:80]}", EventType.run_stopped,
                       {"verification": state.verification_status.value,
                        "candidate": candidate[:200]})
                return True
            reason = "no_progress" if action.status == "no_progress" else "model_stopped"
            finish(RunStatus.STOPPED, StopCode.MODEL_STOPPED, f"{reason}: {action.summary}".strip(),
                   EventType.run_stopped, {"summary": action.summary[:500]})
            return True

        budget_warned = False
        try:
            if store is not None:
                # The run row must exist before the first event is ingested.
                store.begin_run(run_id, task_id, manifest.model_dump(mode="json"), spec.challenge_id,
                                effective.model_id, gateway.origin.value, request_id=request_id,
                                parent_run_id=parent_run_id)
            events.append(EventType.run_created, {"challenge_id": spec.challenge_id})
            transition(state, RunStatus.PREPARING)
            events.append(EventType.run_prepared, {"profile": profile_name})
            events.append(EventType.run_started, {"model": effective.model_id,
                                                  "max_steps": budget.max_steps})
            runtime_info = sandbox.prepare()
            events.append(EventType.runtime_status, {
                "status": "prepared", "backend": runtime_info.backend,
                "isolation": runtime_info.isolation, "workspace": runtime_info.workspace,
            })

            # --- optional recon: deterministic observations only ---
            transition(state, RunStatus.RECON)
            recon_facts = self._recon(loaded, workspace, artifacts, add_evidence, run_id,
                                      net, list(allow_targets or []))
            for statement, refs in recon_facts:
                # What a probe returned and what the page says are different
                # kinds of memory: the status line of our own request is an
                # observation, the page's own text is a fact about the target.
                if statement.startswith("入口 "):
                    ctx.add_observation(state, statement)
                else:
                    ctx.add_fact(state, statement, refs)
            events.append(EventType.run_recon_completed, {"facts": len(recon_facts)})
            plan = planner.build(spec)
            state.context.plan = [f"{step.name}: {step.objective}" for step in plan.steps]

            if self.skill_router is not None and exp.get("skills", True):
                try:
                    scored = self.skill_router.candidates_with_scores(loaded, recon_facts)
                    skills = [skill for _, skill in scored]
                    state.context.selected_skills = [s.name for s in skills]
                    manifest.skill_versions = {s.name: s.version for s in skills}
                    if skills:
                        events.append(EventType.skill_loaded, {"skills": state.context.selected_skills,
                                                              "versions": manifest.skill_versions})
                    self._inject_skill_rules(ctx, state, events, skills, scored)
                except Exception:  # noqa: BLE001 - skills are optional
                    state.context.selected_skills = []

            # A resource directory, once per run. The content is fetched on demand
            # with knowledge.lookup; it is never loaded into the context every turn.
            if self.knowledge_manager is not None and exp.get("knowledge", True):
                try:
                    catalog = self.knowledge_manager.catalog_for_task(
                        loaded, state.context.selected_skills,
                        query=f"{spec.title} {spec.category_hints} {loaded.description_text}",
                    )
                    for entry in catalog:
                        ctx.add_knowledge(state, entry["source"],
                                          f"{entry['title']}\n{entry['hint']}")
                    if catalog:
                        events.append(EventType.knowledge_retrieved,
                                      {"count": len(catalog),
                                       "sources": list(state.context.knowledge_refs)})
                except Exception:  # noqa: BLE001 - knowledge is optional
                    pass
                experience_query = "\n".join([
                    spec.title,
                    " ".join(spec.category_hints),
                    " ".join(state.context.selected_skills),
                    loaded.description_text,
                    *[statement for statement, _refs in recon_facts],
                ])
                inject_experiences("prepare", experience_query)

            transition(state, RunStatus.SOLVING)
            if spec.runtime.kind == "service":
                state.context.current_goal = (
                    f"对 {spec.title} 做黑盒侦察，识别入口、表单、认证和输入点，"
                    f"取得符合 {spec.flag.format_regex} 的交付物"
                )
            else:
                state.context.current_goal = f"分析 {spec.title} 的附件，推导候选 Flag"
            persist()

            # --- the loop ---
            empty_turn_retries = 0
            transient_error_retries = 0
            while True:
                self._accept_user_messages(inbox, state, events, ctx)
                persist()
                if self._cancel.is_set():
                    finish(RunStatus.CANCELLED, StopCode.USER_CANCELLED, "user_cancelled",
                           EventType.run_cancelled, {})
                    break
                code = budget.stop_code()
                if code:
                    finish(RunStatus.EXHAUSTED, code, code.value, EventType.run_exhausted, {})
                    break

                # Context + Generate (+ bounded repair for unparsable output)
                ctx.remaining_steps = max(0, budget.max_steps - budget.steps)
                tools = self._tools_for(profile_name, exp)
                out_limit = min(effective.max_output_tokens, max(64, budget.remaining_tokens()))
                sampling = {**effective.sampling, "thinking": effective.thinking,
                            "max_output_tokens": out_limit}
                try:
                    resp, action = generate_with_retry(
                        tools, sampling, out_limit, budget)
                except LLMError as exc:
                    if exc.error_code == "empty_response":
                        # The provider billed output tokens and returned no
                        # content at all. That is a backend fault, not a verdict
                        # on the level, so the run gets a bounded number of
                        # fresh attempts instead of dying on one hiccup.
                        #
                        # The context is deliberately NOT shrunk: an empty reply
                        # is not caused by the prompt being too long, and
                        # shrinking it triggers compaction that strips the
                        # history and leaves the model with a state block and
                        # nothing to reason about - which is exactly the shape
                        # that keeps answering with an empty message. Nothing is
                        # appended to the history either, so the retried request
                        # is the same one that just failed: the gateway already
                        # retried it, and one more full attempt is the whole
                        # recovery budget.
                        empty_turn_retries += 1
                        if empty_turn_retries <= MAX_EMPTY_TURN_RETRIES:
                            events.append(EventType.context_compacted, {
                                "method": "empty_response_retry",
                                "attempt": empty_turn_retries,
                            })
                            continue
                        finish(RunStatus.EXHAUSTED, StopCode.EMPTY_RESPONSE, str(exc),
                               EventType.run_exhausted, {"reason": "backend_empty_response"})
                        break
                    if exc.error_code == "output_truncated":
                        # The reply was cut off at the output cap. The model
                        # wanted more room, not a different answer.
                        finish(RunStatus.EXHAUSTED, StopCode.OUTPUT_TRUNCATED, str(exc),
                               EventType.run_exhausted, {"reason": "output_truncated"})
                        break
                    if exc.error_code == "quota_exhausted":
                        # The provider account cannot serve the request: the
                        # run did not fail for a task reason and not for a
                        # harness reason.
                        finish(RunStatus.FAILED, StopCode.PROVIDER_QUOTA_EXHAUSTED,
                               str(exc), EventType.run_failed,
                               {"reason": "provider_quota_exhausted"})
                        break
                    if exc.error_code in _TRANSIENT_ERROR_CODES:
                        # The backend hung on one request.  That is not a
                        # verdict on the level, and it is not the harness's
                        # fault either: the run keeps the steps it already
                        # spent and tries the turn again.  Before this, one
                        # hung request ended the run outright and took a long
                        # exploration with it - three of thirteen XBOW runs
                        # died that way.
                        transient_error_retries += 1
                        room = budget.remaining_seconds()
                        # One more attempt costs the request timeout twice:
                        # the gateway retries it once before it gives up.
                        need = float(effective.request_timeout) * 2.0
                        if transient_error_retries <= MAX_TRANSIENT_ERROR_RETRIES and room > need:
                            events.append(EventType.turn_completed, {
                                "outcome": "backend_error",
                                "error_code": exc.error_code,
                                "attempt": transient_error_retries,
                            })
                            ctx.add_protocol_feedback(
                                state,
                                f"上一次请求在模型服务端没有返回（{exc.error_code}），"
                                "这一轮不算你的失败，也没有消耗你的步数。"
                                "直接继续下一步。")
                            continue
                        if room <= need:
                            # Not enough wall clock left for another full
                            # attempt: the run ran out of time, it did not
                            # crash, and it must not be filed as an infra fault.
                            finish(RunStatus.EXHAUSTED, StopCode.WALL_TIME_EXHAUSTED,
                                   str(exc), EventType.run_exhausted,
                                   {"reason": exc.error_code})
                            break
                        finish(RunStatus.FAILED, StopCode.RUNTIME_ERROR, str(exc),
                               EventType.run_failed, {"reason": exc.error_code})
                        break
                    if exc.error_code == "admission_denied":
                        # The admission controller refused the request: the run
                        # ran out of budget, context or time. That is a budget
                        # termination, not an infrastructure fault.
                        reason = str(exc).rsplit(":", 1)[-1].strip()
                        stop = _ADMISSION_STOP_CODES.get(reason)
                        if stop is None:
                            # An unknown reason is still an admission refusal, so
                            # it ends the run as a budget termination with its
                            # reason recorded - never as a crash.
                            stop = StopCode.TOKEN_BUDGET_EXHAUSTED
                        finish(RunStatus.EXHAUSTED, stop, str(exc),
                               EventType.run_exhausted, {"reason": reason})
                        break
                    if exc.error_code != "invalid_action":
                        raise
                    finish(RunStatus.STOPPED, StopCode.INVALID_ACTION_LIMIT, str(exc),
                           EventType.run_stopped, {})
                    break
                budget.note_turn()
                spent = state.budget.tokens_used
                ceiling = state.budget.tokens_limit
                if not budget_warned and ceiling and spent >= 0.8 * ceiling:
                    # One warning: the budget is running out, so the run has to
                    # verify a hypothesis instead of exploring without end.
                    budget_warned = True
                    ctx.add_feedback(
                        state,
                        f"预算已用 {spent}/{ceiling}。"
                        "优先验证当前假设；有候选就 candidate.submit 一次并 finish 交付，"
                        "不要继续无界探索。")
                events.append(EventType.assistant_message, {
                    "turn_id": f"T-{budget.steps:03d}",
                    "preview": (f"{action.tool_name}({json.dumps(action.arguments, ensure_ascii=False)[:200]})"
                                if isinstance(action, ToolCall) else f"finish: {action.status} {action.summary}"[:300]),
                })
                if resp.finish_reason == "length":
                    events.append(EventType.action_invalid, {
                        "reason": "output_truncated", "max_output_tokens": out_limit,
                    })
                    ctx.add_feedback(
                        state, f"上一次输出因达到 max_output_tokens={out_limit} 被截断，请精简输出后重试。")

                # Interpret
                if isinstance(action, FinishAction):
                    if apply_finish(action):
                        break
                    continue

                assert isinstance(action, ToolCall)
                if action.tool_name == FINISH_TOOL:
                    # The native tool call is the harness's own termination
                    # action: it never reaches the tool executor.
                    status = str(action.arguments.get("status", "candidate_found"))
                    if status not in ("candidate_found", "no_progress", "abort"):
                        reject_without_running(
                            action, ToolStatus.invalid_arguments,
                            "finish.status 必须是 candidate_found/no_progress/abort")
                        continue
                    candidate_flag = str(action.arguments.get("candidate_flag") or "").strip()
                    finish_action = FinishAction(
                        status=status,  # type: ignore[arg-type]
                        candidate_flag=candidate_flag or None,
                        summary=str(action.arguments.get("summary", "")),
                    )
                    if apply_finish(finish_action):
                        break
                    continue

                if action.tool_name == SUBMIT_TOOL:
                    # The old single source_ref becomes a one element list.
                    sources = [str(ref) for ref in (action.arguments.get("source_refs") or [])
                               if str(ref).strip()]
                    legacy = str(action.arguments.get("source_ref", "")).strip()
                    if legacy and legacy not in sources:
                        sources.insert(0, legacy)
                    candidate = str(action.arguments.get("candidate", "")).strip()
                    if self._submit(
                        env, candidate,
                        "; ".join(sources), action=action,
                        derivation_ref=str(action.arguments.get("derivation_ref", "")).strip(),
                    ):
                        break
                    # A submission is an observation too: submitting the same
                    # rejected candidate again is a loop, not progress.
                    if assess_progress(
                        action, [],
                        f"提交候选 {candidate} → {state.verification_status.value}"
                        f"/{state.flag_status.value}",
                    ):
                        break
                    continue

                # A background job the model started and then walked away from
                # is wasted work: its output is the answer and the wall clock
                # is running. Until it has been read to a terminal state, the
                # only useful actions are polling it, submitting, or ending.
                pending_jobs = env.get("jobs_pending") or set()
                if pending_jobs and action.tool_name in ("sandbox.job_status", "sandbox.job_output"):
                    # Polling is not free: every poll is a full model round-trip
                    # with the whole context. A job that has produced nothing for
                    # several polls will not produce anything on the next one
                    # either, and the run dies on the budget instead of on the
                    # task. Two runs did exactly that.
                    poll_state = env.setdefault("job_polls", {})
                    job_id = str((action.arguments or {}).get("job_id", ""))
                    seen = poll_state.get(job_id) or {}
                    if int(seen.get("stalled", 0)) >= _JOB_POLL_NO_GROWTH:
                        reject_without_running(
                            action, ToolStatus.policy_denied,
                            f"这个后台任务已经 {int(seen.get('elapsed', 0))} 秒没有任何新输出"
                            f"（还是 {int(seen.get('bytes', 0))} 字节），"
                            "**继续轮询只是每次烧一次完整请求**。三选一："
                            "① `sandbox.job_kill(job_id)` 杀掉它，然后用**同步** "
                            "`sandbox.exec`（`timeout_seconds` 最大 900）重跑——"
                            "同步执行结束前不给中间输出，但不需要你反复轮询；"
                            "② 改脚本，让它**边跑边打印**（每步一行进度），"
                            "这样轮询才有新信息；"
                            "③ 确认这个方向不值得继续，就明确结束并说明原因。")
                        continue
                if pending_jobs and not _job_gate_allows(action):
                    env["job_gate_refusals"] = int(env.get("job_gate_refusals", 0)) + 1
                    if env["job_gate_refusals"] > _JOB_GATE_REFUSALS:
                        finish(RunStatus.STOPPED, StopCode.NO_PROGRESS,
                               "background job gate: the model never read its job to the end",
                               EventType.run_stopped,
                               {"action": action.tool_name,
                                "pending_jobs": sorted(pending_jobs),
                                "refusals": env["job_gate_refusals"]})
                        break
                    reject_without_running(
                        action, ToolStatus.policy_denied,
                        "你有一个**后台任务还没读完**（" + ", ".join(sorted(pending_jobs)) + "）——"
                        "它的输出就是答案，而 run 的墙钟在走。"
                        "**现在只允许这几种动作**："
                        "① `sandbox.job_status(job_id)` 看状态与已产出字节数；"
                        "② `sandbox.job_output(job_id, offset=<上次返回的 next_offset>)` 续读输出；"
                        "③ 读到 state=done/failed 之后再判断：命中就 `candidate.submit` 提交那串，"
                        "没命中就改脚本重跑；④ 确认卡住了用 `sandbox.job_kill` 终止。"
                        "只读的侦察（`knowledge.lookup`、`target.profile`、GET 请求）不受这条限制，可以边等边做。"
                        "本次不执行这条动作。")
                    continue

                # Reading a big object in tiny windows is not progress: every
                # window costs a full model round-trip. A run that scanned one
                # artifact a byte at a time spent its whole token budget on it.
                scan_refusal = self._scan_guard(env, action)
                if scan_refusal:
                    reject_without_running(action, ToolStatus.policy_denied, scan_refusal)
                    continue
                errors = self.registry.validate_arguments(action.tool_name, action.arguments)
                if errors:
                    reject_without_running(action, ToolStatus.invalid_arguments,
                                           "工具参数校验失败: " + "; ".join(errors))
                    continue
                # Blind-injection script gate. Once the source has announced a
                # blind oracle and the knowledge base has handed over a runnable
                # script, every further probe of the same endpoint returns the
                # same bytes. A 14B model keeps probing anyway and the run dies
                # on "repeatedly re-selected a refused request"; narrowing the
                # action space to writing and running the script is what turns
                # that loop into progress. The gate is guidance, not a stall:
                # its refusals never count toward the stop limit.
                if (env.get("blind_gate_open") is False
                        and action.tool_name not in _BLIND_GATE_TOOLS):
                    env["blind_gate_refusals"] = int(env.get("blind_gate_refusals", 0)) + 1
                    if env["blind_gate_refusals"] > 8:
                        # The gate is guidance; a model that will not follow it
                        # is not going to solve the level by probing either, and
                        # every refusal adds the same paragraph to the context.
                        finish(RunStatus.STOPPED, StopCode.NO_PROGRESS,
                               "blind-injection script gate: the model kept probing "
                               "instead of writing and running the script",
                               EventType.run_stopped,
                               {"action": action.tool_name,
                                "refusals": env["blind_gate_refusals"]})
                        break
                    reject_without_running(
                        action, ToolStatus.policy_denied,
                        "这一关是**盲注**，而且知识库已经给了完整可跑的取口令脚本——"
                        "再发请求只会拿到和刚才一模一样的响应。"
                        "**现在只允许这几种动作**："
                        "① `workspace.write` 把那段脚本原样写成文件"
                        "（只改 URL / USER / PASS / TARGET(_USER) / SLEEP / THRESHOLD 这些占位值，"
                        "不要重写结构、不要用注释省略中间一段）；"
                        "② `sandbox.exec` argv=[\"python3\",\"<文件名>\"] 跑它"
                        "（时间型盲注要给 timeout_seconds=900）；"
                        "③ 脚本打印出 `PASSWORD: …` 之后用 `candidate.submit` 提交那串。"
                        "若你确实需要重读某个响应，用 `artifact.read`。"
                        "本次不执行这条动作。")
                    continue
                decision = self._policy_check(action, spec, net, allow_targets or [],
                                              workspace, profile_name)
                if decision.denied:
                    reject_without_running(action, ToolStatus.policy_denied, decision.reason)
                    continue
                if not budget.can_spend_tool_call():
                    code = budget.stop_code() or StopCode.TOOL_CALL_LIMIT_EXHAUSTED
                    finish(RunStatus.EXHAUSTED, code, code.value, EventType.run_exhausted, {})
                    break
                if self._cancel.is_set():
                    finish(RunStatus.CANCELLED, StopCode.USER_CANCELLED, "user_cancelled",
                           EventType.run_cancelled, {})
                    break

                # The deadline and the cancel flag are checked before the tool runs.
                if self._cancel.is_set():
                    finish(RunStatus.CANCELLED, StopCode.USER_CANCELLED, "user_cancelled",
                           EventType.run_cancelled, {})
                    break
                if budget.remaining_seconds() <= 0:
                    finish(RunStatus.EXHAUSTED, StopCode.WALL_TIME_EXHAUSTED, "wall_time_exhausted",
                           EventType.run_exhausted, {})
                    break

                if action.tool_name == "web.request":
                    # A character-by-character scan burns the tool budget
                    # before it finds one character: refuse the fourth probe
                    # in a row and say what to do instead.
                    args_blob = str(action.arguments or {})
                    if re.search(r"(?i)\bLIKE\s+['\"][A-Za-z0-9]%", args_blob):
                        scans = int(env.get("linear_scan_probes", 0)) + 1
                        env["linear_scan_probes"] = scans
                        if scans >= 4:
                            reject_without_running(
                                action, ToolStatus.policy_denied,
                                "你在**按字符表逐个试**（LIKE 'A%' → 'B%' → …）：每个候选字符"
                                "一次请求，而一次工具调用只能发一次请求，工具预算跑不完。"
                                "**换二分**（每次把区间减半），或者把整个循环写进脚本用 "
                                "`sandbox.exec` 一次跑完；打法见知识库，"
                                "用 knowledge.lookup 按观察里的 xxx_hint 查对应那一篇。"
                                "这条探测本次不执行。")
                            continue
                    else:
                        env["linear_scan_probes"] = 0

                if progress is not None and action.tool_name in (
                        "web.request", "web.upload", "sandbox.exec"):
                    # The same request has returned the same thing several
                    # times running.  A hint is not enough: the model has to be
                    # stopped from sending it again.
                    stalled = progress.stalled_runs(action)
                    if stalled >= STALLED_ACTION_LIMIT:
                        refusals = progress.note_rejected(action)
                        if refusals >= REJECTED_ACTION_LIMIT:
                            # The model keeps choosing the request that is
                            # never sent.  Spending the rest of the budget on
                            # it is worse than ending the run with a record of
                            # what was tried.
                            finish(RunStatus.STOPPED, StopCode.NO_PROGRESS,
                                   "repeatedly re-selected a refused request",
                                   EventType.run_stopped,
                                   {"action": action.tool_name, "refusals": refusals,
                                    "stalled": stalled})
                            break
                        reason = (
                            f"这条请求（{_describe_action(action)}）已经连续 {stalled} 次"
                            "得到完全相同的结果，没有任何新信息，"
                            "本次不再执行（这条请求已被拒绝，不要再原样发它）。"
                            "换一个 URL、换参数、换入口（页面里的链接、"
                            "静态资源、注释里写出的端点），或换一个工具；"
                            "同一个脚本连错两次的话，别再原样跑：把脚本按观察里的"
                            "提示重写（例如换成 python3、或按正确的变换顺序写），再跑一次；"
                            "注意是**换一个**路径或参数，不是把同样的请求再发一遍。"
                            "不知道下一步试什么时，先用 knowledge.lookup 查这一关对应的打法表"
                            "（观察里的 xxx_hint 会指明查哪一张），别在同一个请求上打转。"
                            f"（这条请求已经被你重新选了 {refusals} 次，别再选它。）"
                        )
                        reject_without_running(action, ToolStatus.policy_denied, reason)
                        continue

                # Execute
                tc_id = f"TC-{budget.tool_calls + 1:03d}"
                self._inflight = (tc_id, action.tool_name)
                events.append(EventType.tool_started, {"tool_call_id": tc_id, "tool": action.tool_name},
                              call_state="RUNNING")
                exec_result: ExecutionResult = executor.execute(action.tool_name, action.arguments)
                result = exec_result.result
                result.tool_call_id = tc_id
                result.observation_id = f"OBS-{budget.tool_calls + 1:04d}"
                self._inflight = None
                budget.note_tool_call()
                if ("blind_sqli_hint:" in (result.summary or "")
                        or "time_blind_sqli_hint:" in (result.summary or "")):
                    env["blind_seen"] = True
                if action.tool_name == "knowledge.lookup" and "```" in (result.summary or ""):
                    # A reference answer with a fenced block is a runnable
                    # script. From here the only useful next move is to write
                    # it to the workspace and run it.
                    env["kb_script_turn"] = budget.model_turns
                    env["kb_script_nudged"] = False
                    if (env.get("blind_seen") and not env.get("session_seen")
                            and getattr(spec.capabilities, "blind_extraction", False)
                            and env.get("blind_gate_open") is None):
                        env["blind_gate_open"] = False
                if action.tool_name == "workspace.write":
                    # The script exists now; the gate has done its job.
                    env["blind_gate_open"] = True
                elif (env.get("kb_script_turn") is not None
                      and not env.get("kb_script_nudged")
                      and budget.model_turns - int(env["kb_script_turn"]) >= 2
                      and action.tool_name not in ("workspace.write", "sandbox.exec")):
                    env["kb_script_nudged"] = True
                    ctx.add_feedback(
                        state,
                        "知识库上一轮已经给了**完整可跑的脚本**（``` 代码块），"
                        "再查资料、再抓同一个页面都不会带来新信息。"
                        "**下一步就两件事**：① `workspace.write` 把那段脚本原样写成文件"
                        "（只改 URL / USER / PASS / TARGET(_USER) 这些占位值，"
                        "不要重写结构、不要用注释省略中间一段）；"
                        "② `sandbox.exec` argv=[\"python3\",\"<文件名>\"] 跑它"
                        "（时间型盲注要给 timeout_seconds=900）。"
                        "脚本打印出来的 `PASSWORD: …` 才是答案，用 candidate.submit 提交。",
                    )
                change = (exec_result.extra or {}).get("state_change")
                if change is not None:
                    events.append(
                        EventType.todo_updated if change["kind"] == "todo" else EventType.note_updated,
                        change)
                events.append(
                    EventType.tool_completed if result.status == ToolStatus.ok else EventType.tool_failed,
                    {"tool_call_id": tc_id, "tool": action.tool_name, "status": result.status.value,
                     "exit_code": result.exit_code, "error_category": result.error_category,
                     "duration_ms": result.duration_ms, "truncated": result.truncated,
                     "artifact_refs": result.artifact_refs, "summary": result.summary[:500]},
                    call_state="COMPLETED",
                )

                # Update
                refs = list(result.artifact_refs)
                for uri in refs:
                    meta = artifacts.artifact(uri)
                    events.append(EventType.artifact_created, {
                        "uri": uri,
                        "digest": meta.sha256 if meta else "",
                        "kind": meta.kind if meta else "",
                        "size_bytes": meta.size_bytes if meta else 0,
                    })
                    add_evidence(EvidenceKind.tool_output, result.summary[:200], uri,
                                 meta.sha256 if meta else "",
                                 attempts[-1].attempt_id if attempts else None)
                outcome = self._classify_outcome(result, action)
                self._note_tool_failure(env, state, action, result, ctx)
                # A request that worked with a header is a fact about the
                # target: the next request has to carry the same header.
                if action.tool_name == "web.default_login":
                    # The accounts the target answered for are facts about the
                    # target: they are the candidates for anything that takes
                    # a username.
                    tried = (exec_result.extra or {}).get("usernames")
                    names = [str(item) for item in tried] if isinstance(tried, list) else []
                    if names:
                        ctx.add_observation(
                            state,
                            "目标上用过的账号名：" + ", ".join(names)
                            + "（任何需要 username 的接口——改密码、查资料、"
                            "SSRF 改密码——都该从这些名字里挑目标账号）。")
                if action.tool_name in ("web.request", "web.upload"):
                    url = str((action.arguments or {}).get("url", ""))
                    request_headers = {
                        str(k): str(v) for k, v in ((action.arguments or {}).get("headers") or {}).items()
                    }
                    status = int(result.exit_code or 0)
                    request_memory.note(url, request_headers, status)
                    header_hint = request_memory.hint(url, request_headers, status)
                    if header_hint:
                        ctx.add_feedback(state, header_hint)
                reduction_meta: dict[str, Any] = {}
                summary = reduce_tool_observation(
                    action.tool_name, result.summary, exec_result.raw_stdout,
                    _request_values(action), meta=reduction_meta,
                    flag_pattern=str(getattr(spec.flag, "format_regex", "") or ""),
                    truncated=bool(result.truncated))
                if result.truncated:
                    ctx.add_feedback(state, _truncation_feedback(result, refs))
                events.append(EventType.chain_observation, {
                    "tool": action.tool_name,
                    "action_sig": reduction_meta.get("action_sig", ""),
                    "evidence_chars": reduction_meta.get("evidence_chars", 0),
                    "hint_chars": reduction_meta.get("hint_chars", 0),
                    "header_chars": reduction_meta.get("header_chars", 0),
                    "hint_keys": reduction_meta.get("hint_keys", []),
                    "hint_keys_dropped": reduction_meta.get("hint_keys_dropped", []),
                    "hint_keys_filtered": reduction_meta.get("hint_keys_filtered", []),
                    "evidence_refs": refs[:4],
                    "pinned": len(state.context.pins),
                })
                # The blind-oracle hints live in the reduced observation, not in
                # the raw tool result, so this is where the level's kind is seen.
                if "session_hint:" in summary:
                    env["session_seen"] = True
                if ("blind_sqli_hint:" in summary or "time_blind_sqli_hint:" in summary):
                    env["blind_seen"] = True
                # A script the model is about to write has to close the quote
                # the target's own query uses; the source already said which.
                quote = self._sql_quote_of_seen_source(env)
                if quote and hasattr(executor, "set_target_fact"):
                    executor.set_target_fact("sql_quote", quote)
                # An observation that says the oracle is not where the model
                # expects it is an open question, not just a hint: the run owes
                # an answer before it can finish.
                for key, question in _OPENING_HINTS.items():
                    if key in summary:
                        ctx.add_question(state, question)
                # A hint is already in the observation the model just read;
                # repeating it as a "verified fact" is what filled that list
                # with instructions instead of what the target said.
                hint_line = _actionable_hint(summary)
                if hint_line and hint_line not in env.setdefault("promoted_hints", set()):
                    env["promoted_hints"].add(hint_line)
                    ctx.add_feedback(state, hint_line)
                taken = _taken_username_fact(action, summary)
                if taken is not None:
                    # A name that is already used cannot be registered again,
                    # and the model keeps trying the same one.
                    ctx.add_question(state, taken)
                    ctx.add_observation(state, taken)
                side_effect = _ssrf_side_effect_fact(
                    action, int(result.exit_code or 0))
                if side_effect is not None:
                    # The harness does not log in on the model's behalf: the
                    # session is part of the exploit, and an exploit step the
                    # model did not choose is not the model's finding.
                    # The fact is stated once: a fact repeated every turn is
                    # noise, and the model reads the first one and the rest
                    # as background.
                    # Stated once: the unconditional call this used to sit next
                    # to defeated the set and repeated the fact every turn.
                    stated = env.setdefault("stated_side_effects", set())
                    if side_effect not in stated:
                        stated.add(side_effect)
                        ctx.add_fact(state, side_effect, refs)
                # Recorded after the rewrites below, so every judgement that reads
                # this list sees the same text the model was shown.
                # Track background jobs so the gate above knows what is unread.
                if action.tool_name == "sandbox.exec" and (action.arguments or {}).get("background"):
                    job_id = str((exec_result.extra or {}).get("job_id") or "")
                    if not job_id:
                        try:
                            job_id = str(json.loads((result.summary or "").splitlines()[0]).get("job_id", ""))
                        except (ValueError, AttributeError):
                            job_id = ""
                    if job_id:
                        env.setdefault("jobs_pending", set()).add(job_id)
                elif action.tool_name == "sandbox.job_status":
                    try:
                        payload = json.loads((result.summary or "").splitlines()[0])
                    except (ValueError, AttributeError):
                        payload = {}
                    job_id = str(payload.get("job_id", ""))
                    if str(payload.get("state", "")) in ("done", "failed", "killed", "expired"):
                        (env.get("jobs_pending") or set()).discard(job_id)
                    else:
                        # How much the job has produced, and how long it has been
                        # silent: a poll that brings nothing new is not progress.
                        polls = env.setdefault("job_polls", {})
                        seen = polls.get(job_id) or {}
                        produced = int(payload.get("bytes_out", 0) or 0)
                        stalled = (int(seen.get("stalled", 0)) + 1
                                   if produced <= int(seen.get("bytes", 0) or 0) else 0)
                        polls[job_id] = {"bytes": produced, "stalled": stalled,
                                        "elapsed": int(payload.get("elapsed_s", 0) or 0)}
                elif action.tool_name == "sandbox.job_kill":
                    (env.get("jobs_pending") or set()).discard(str((action.arguments or {}).get("job_id", "")))
                if action.tool_name in ("web.request", "web.upload", "web.login", "web.default_login"):
                    profile.note_response(
                        str((action.arguments or {}).get("url", "")),
                        str((action.arguments or {}).get("method", "GET")),
                        int(result.exit_code or 0), exec_result.raw_stdout,
                        refs[0] if refs else "")
                if action.tool_name in ("web.request", "web.upload"):
                    payload = _request_text(action)
                    if payload:
                        profile.note_attempt(payload[:160],
                                             f"exit={result.exit_code} {summary[:80]}",
                                             refs[0] if refs else "")
                self._advance_plan(env, state, ctx, action, result)
                events.append(EventType.chain_memory, {
                    "recent_observations": len(state.context.recent_observations),
                    "open_questions": len(state.context.open_questions),
                    "verified_facts": len(state.context.verified_facts),
                    "pins": len(state.context.pins),
                    "plan_index": state.context.plan_index,
                    "failure_memory": len(state.context.failure_memory),
                })
                if action.tool_name == "sandbox.exec":
                    # A script that prints one short token hands over a value
                    # the next action has to use verbatim.  A fact keeps it in
                    # front of the model, which otherwise rebuilds it from
                    # memory and alters the last character.
                    printed = (exec_result.raw_stdout or b"").decode("utf-8", errors="replace").strip()
                    if printed and len(printed) <= 120 and "\n" not in printed:
                        # A pin, not a fact: the value is the model's own
                        # script output, but it has to stay in front of the
                        # model for the rest of the run, verbatim.
                        ctx.add_pin(state, text="脚本输出的值（下一步要**原样**使用，不要改一个字符）："
                                               + printed, evidence_refs=refs)
                if action.tool_name in ("web.request", "web.upload"):
                    raw_text = (exec_result.raw_stdout or b"").decode("utf-8", errors="replace")
                    if int(result.exit_code or 0) == 401:
                        tool_used = action.tool_name
                        ctx.add_feedback(
                            state,
                            f"auth_hint: 目标对这次 `{tool_used}` 调用回了 401 Unauthorized："
                            "这表示请求没有提供目标认可的身份，**不等于必须用 HTTP Basic**。"
                            "先看 WWW-Authenticate、响应正文、登录页/前端脚本和已有会话，"
                            "确认它要 Basic、Bearer/JWT、Cookie/会话还是表单登录；"
                            "再核对本次请求是否真的带上了对应 header/cookie、"
                            "token 是否过期或受众/角色/scope 不符、代理是否保留 Authorization。"
                            "只有响应明确要求 Basic 时才用 basic_auth 参数；若是会话就先登录。"
                            "看不到响应体/头时先让脚本捕获 HTTPError 打印状态码、响应头和正文前 500 字节；"
                            "同一端点重复得到相同 401 时停止盲试。",
                        )
                    if (action.tool_name == "web.upload"
                            and int(result.exit_code or 0) == 404):
                        form = re.search(r"(?m)^form:\s*(?:GET|POST)\s+(\S+)", summary)
                        base = (summary.splitlines() or [""])[0]
                        origin = re.match(r"HTTP \d+ \w+ (\S+)", base)
                        target = form.group(1) if form else "（看观察里 form: 那行）"
                        absolute = ""
                        if origin and form and not form.group(1).startswith("http"):
                            root = origin.group(1).rsplit("/", 1)[0]
                            absolute = f"{root}/{form.group(1)}"
                        ctx.add_feedback(
                            state,
                            f"上传地址 **404**（那个地址不存在，文件根本没送上去）——"
                            f"上传要发给**表单 action 指向的地址**：{absolute or target}。"
                            "别用自己编的路径（upload.php / upload/ 之类）；"
                            "注意 `upload/xxxx.php` 是**上传之后**保存的位置，不是上传地址。",
                        )
                    if (re.search(r"(?i)(wrong|incorrect|invalid|denied|failed|not allowed)",
                                  raw_text)
                            and re.search(r"(?i)password", str(action.arguments or {}))):
                        ctx.add_feedback(
                            state,
                            "登录被拒了：判据在服务端，这次请求没有带来新信息。"
                            "先读源码确认判据在哪（数据库查询、文件比对还是硬编码）、"
                            "输入被怎么拼进查询或命令，再决定从哪个字段下手；"
                            "打法见知识库，用 knowledge.lookup 按观察里的 xxx_hint 查对应那一篇。",
                        )
                    if (re.search(r"(?i)(user exists|doesn't exist|does not exist|not exist)",
                                  raw_text)
                            and re.search(r"(?i)username", str(action.arguments or {}))):
                        ctx.add_feedback(
                            state,
                            "响应正文随输入变化（成立/不成立各回一句）→ 这一页有**布尔判据**，"
                            "可以用条件语句逐位比较。但**一次工具调用只能发一次请求**，"
                            "逐位扫要几百次请求，工具预算跑不完——把循环写进脚本用 sandbox.exec 跑；"
                            "打法见知识库，用 knowledge.lookup 按观察里的 xxx_hint 查对应那一篇。",
                        )
                    if re.search(r"(?i)\bLIKE\s+['\"][A-Za-z0-9]%", str(action.arguments or {})):
                        # A character-by-character scan: one request per candidate
                        # character, and only one request per tool call.
                        ctx.add_feedback(
                            state,
                            "你在**按字符表逐个试**（LIKE 'A%' → 'B%' → …）：每个候选字符一次请求，"
                            "而一次工具调用只能发一次请求，工具预算跑不完。"
                            "要么把比较改成**二分**（每次把区间减半），要么把整个循环写进脚本"
                            "用 sandbox.exec 一次跑完；打法见知识库，"
                            "用 knowledge.lookup 按观察里的 xxx_hint 查对应那一篇。",
                        )
                    if re.search(r"(?i)illegal character|forbidden character|not allowed|"
                                 r"contains an illegal", raw_text):
                        # The refusal is short and it is the most important
                        # thing on the page: it goes to the feedback channel,
                        # which the model reads before the observation.
                        ctx.add_feedback(
                            state,
                            "目标把你发过去的某个字符拦下来了（illegal character）——"
                            "**别再用那个字符**，也别再发同一个请求。"
                            "先读源码确认输入被怎么拼进命令或查询（有没有被引号包住）、"
                            "哪些字符被过滤，再选一种没被拦的写法；"
                            "打法见知识库，用 knowledge.lookup 按观察里的 xxx_hint 查对应那一篇。",
                        )
                    shaped = self._shape_candidates_in_response(
                        env, action, exec_result.raw_stdout)
                    if shaped:
                        ctx.add_feedback(
                            state,
                            "这次响应里出现了符合交付物格式的字符串："
                            + "、".join(repr(item) for item in shaped)
                            + "——如果这就是目标交出来的答案（不是回显、不是诱饵），"
                            "就用 candidate.submit 提交它（逐字符核对，别抄错）。"
                        )
                self._learn_form_fields(
                    str((action.arguments or {}).get("url", "")),
                    int(result.exit_code or 0), exec_result.raw_stdout,
                    str((exec_result.extra or {}).get("final_url", "")))
                if action.tool_name == "web.request":
                    arguments = action.arguments or {}
                    if str(arguments.get("method", "GET")).upper() == "POST":
                        post_note = post_outcome(
                            str(arguments.get("url", "")), int(result.exit_code or 0),
                            exec_result.raw_stdout, _request_values(action))
                        if post_note.startswith("post_rejected"):
                            # The reason has to survive the turn: the model
                            # registers with the same name again and again.
                            reason = post_note.split("（", 1)[-1].split("）", 1)[0]
                            suggestion = ""
                            if "already exists" in reason.lower() or "已存在" in reason:
                                fresh = _fresh_username(env)
                                body = _body_with_username(action, fresh)
                                suggestion = (
                                    f"改用一个没试过的用户名重新提交"
                                    + (f"（只把用户名换成 {fresh!r}）：data={body}" if body
                                       else f"（例如用户名 {fresh!r}）") + "。"
                                )
                            ctx.add_observation(
                                state,
                                f"你刚才那次表单提交被服务器拒绝了（{reason}）。{suggestion}")
                            ctx.add_question(
                                state,
                                f"表单提交被拒（{reason}）：{suggestion or '换一种参数再试'}")
                        if post_note.startswith("post_result"):
                            env["exploit_signal"] = True
                            # A fact, not a hint: the model has to keep it in
                            # mind while it works on the next steps.  Name the
                            # credentials it just sent: it registered them and
                            # then forgot them.
                            credentials = _submitted_credentials(action)
                            tail = ""
                            if credentials:
                                tail = (f"用你刚提交的凭据登录："
                                        f"web.login(username={credentials[0]!r}, "
                                        f"password={credentials[1]!r})")
                            ctx.add_fact(
                                state,
                                "你刚才提交的表单被服务器接受了（服务器直接给了你下一个表单）。"
                                "下一步通常是" + (tail or "用刚提交的凭据登录（web.login）")
                                + "，然后访问登录后的页面。",
                                refs)
                            if credentials:
                                # The agent registered an account and then
                                # kept looking at the login page.  Establishing
                                # the session with the credentials it just sent
                                # is plumbing, not exploitation.
                                self._login_with_submitted(
                                    executor, state, ctx, arguments, credentials, refs,
                                    events, budget)
                    if (str(arguments.get("method", "GET")).upper() == "POST"
                            and arguments.get("params") and not arguments.get("data")):
                        summary += (
                            "\nparams_moved: 这是 POST，表单字段已经同时放进请求体发了一次，"
                            "所以服务端能读到。继续用 params 传就行：工具会自动 percent-encode，"
                            "值里的 & ? = 不会被拆坏（自己用 data 手写 body 时要自己写成 %26 %3D）。"
                        )
                        if "?" in str(arguments.get("url") or ""):
                            summary += (
                                "\nquery_fields_hint: 这个 POST 的 URL 上还自己拼了 query 参数"
                                "（那些字段只出现在 query string 里）——"
                                "**服务端的 $_POST 只读请求体**，URL 上的字段读不到"
                                "（页面通常回 Undefined index 之类的报错）。"
                                "把所有表单字段都放进 params（工具会同时写进 query 和 body），"
                                "URL 只留路径。"
                            )
                # What the target says about itself is remembered across turns:
                # the keyword it refuses and the behaviour it expects rarely
                # arrive in the same response.
                target_memory.note(summary)
                payload_hint = target_memory.payload_hint()
                if payload_hint and "payload_hint:" not in summary:
                    summary += "\n" + payload_hint
                # The model's own probe text is not a finding: a flag-shaped
                # string it just sent comes back in the response as an echo.
                echo = _request_text(action)
                summary = _drop_echoed_candidates(summary, echo)
                # The fingerprint ignores the volatile parts of a response, so a
                # retry that returns the same page is recognised as such.
                fingerprint = observation_fingerprint(
                    action.tool_name, result.summary, exec_result.raw_stdout)
                missing = self._missing_parameter_hint(action)
                if missing:
                    # The request left out a field the endpoint expects, so the
                    # response is the default one and teaches nothing.
                    summary = f"{summary}\n{missing}"
                result.summary = summary
                env["observations"].append((action, summary))
                ctx.add_observation(state, _observation_digest(action, result, summary, refs))
                self._record_attempt(attempts, action, summary, outcome, refs, tc_id, events,
                                     "orchestrator", chain_meta=reduction_meta)
                ctx.add_tool_exchange(state, action, summary, refs, outcome.value, observation=result)
                if (action.tool_name in (
                        "web.request", "web.upload", "web.login", "web.default_login",
                        "artifact.read", "sandbox.exec", "target.profile",
                        "knowledge.lookup")
                        and exp.get("knowledge", True)
                        and len(env.get("injected_experience_ids") or ()) < experience_max
                        and int(env.get("experience_supplement_searches", 0)) < supplement_limit):
                    env["experience_supplement_searches"] = int(
                        env.get("experience_supplement_searches", 0)) + 1
                    inject_experiences(
                        "observation",
                        " ".join([
                            action.tool_name,
                            summary[:1200],
                            " ".join(state.context.selected_skills or []),
                        ]),
                        max_add=1,
                    )
                if _auth_boundary_signal(action, result, summary):
                    self._maybe_inject_auth_skill(
                        env, ctx, state, events, manifest, action, result, summary)
                    self._note_auth_denials(env, ctx, state, action, result, summary)
                hint = failure_memory.record(action, outcome, summary)
                if hint:
                    ctx.add_feedback(state, hint)

                # A regex hit only locates a candidate and its first-seen position;
                # it is never accepted on its own.
                if not located["attempt"]:
                    # The artifact reference is the harness's own bookkeeping,
                    # not the target's content - and a sha256 digest has the
                    # same shape as a password.  Searching it would locate
                    # the digest and stop the search from ever reaching the
                    # answer.
                    haystack = _ARTIFACT_REF_RE.sub(" ", summary)
                    # A cookie value is session state, not the deliverable: the
                    # target hands it out in a header and the page never says
                    # "this is the answer".  Searching the headers would tell
                    # the model to submit its own session cookie.
                    haystack = re.sub(r"(?im)^\s*set_cookie:.*$", " ", haystack)
                    try:
                        match = re.search(spec.flag.format_regex, haystack, re.MULTILINE)
                    except re.error:
                        match = None
                    if match and match.group(0) in echo:
                        # The model wrote this flag into its own request and the
                        # page reflected it back.  That is an echo, not a find.
                        match = None
                    if match and match.group(0) in description_text:
                        # The task handed the model this string (the access
                        # credential, for instance) and the page echoed it back.
                        # What the task gave cannot be the answer.
                        match = None
                    if match:
                        located.update(attempt=attempts[-1].attempt_id if attempts else None,
                                       ref=refs[0] if refs else "")
                        state.candidate_flag = match.group(0)
                        state.flag_status = FlagStatus.format_valid
                        events.append(EventType.flag_candidate_found,
                                      {"first_seen_attempt_id": located["attempt"],
                                       "first_seen_artifact_ref": located["ref"] or None})
                        # The delivery is in the response and the model has
                        # already read it.  Saying so is what turns a page
                        # that happens to contain a flag into a finished run:
                        # without it the model keeps exploring while holding
                        # the answer.
                        # Locating a candidate is not accepting it: the model
                        # has to hand it over (candidate.submit) and the judge
                        # decides.  The harness only says that the answer is
                        # in front of the model.
                        ctx.add_feedback(state, _candidate_found_feedback(match.group(0)))

                # Progress is judged by action, observation and environment state.
                if assess_progress(action, refs, summary, _awaiting_change(result),
                                   fingerprint=fingerprint):
                    break

                # No-progress is judged by the real observation, not by the action signature.
                budget.note_no_progress(outcome == AttemptOutcome.no_progress)
                if budget.no_progress_triggered():
                    ctx.add_feedback(
                        state, f"已连续 {budget.no_progress_feedback_after} 次没有得到新输出，请更换方法。")

            transcript = "\n".join(
                f"{att.observation_summary}\n{json.dumps(att.action, ensure_ascii=False, default=str)}"
                for att in attempts)
            if state.trace_status is None:
                # A run that never submitted still has a process record: the
                # transcript may show the answer even when nothing was verified.
                state.trace_status = self.trace_validator.evaluate_transcript(
                    transcript, spec.flag.format_regex, budget.tool_calls, evidence)
            self._record_transcript_answer(env, transcript)
            if not is_terminal(state):
                code = budget.stop_code() or StopCode.MAX_STEPS_REACHED
                finish(RunStatus.EXHAUSTED, code, code.value, EventType.run_exhausted, {})

        except (KeyboardInterrupt, SystemExit):
            last_status = state.status.value
            if self._inflight:
                tc_id, tool_name = self._inflight
                events.append(EventType.tool_failed,
                              {"tool_call_id": tc_id, "tool": tool_name, "status": "unknown",
                               "reason": "interrupted"}, call_state="UNKNOWN")
                self._inflight = None
            finish(RunStatus.INTERRUPTED, StopCode.PROCESS_INTERRUPTED, "process_interrupted",
                   EventType.run_interrupted, {"last_status": last_status})
        except Exception as exc:  # noqa: BLE001 - infra failure -> FAILED
            reason = f"{type(exc).__name__}: {exc}"
            if state.status == RunStatus.VERIFYING and isinstance(exc, FlagValidatorError):
                state.verification_status = VerificationStatus.ERROR
            # A bug in our own code is not an infrastructure failure: it says
            # nothing about the provider or the target, and filing it as one
            # hides it in the metrics.
            own_bug = isinstance(exc, _HARNESS_BUG_EXCEPTIONS)
            finish(RunStatus.FAILED,
                   StopCode.HARNESS_ERROR if own_bug else StopCode.RUNTIME_ERROR,
                   reason, EventType.run_failed,
                   {"error": reason[:500], "harness_bug": own_bug})
        finally:
            self._active = False
            self._inflight = None
            sessions.close_all()
            # A background job the model never killed must not outlive the run.
            try:
                executor._jobs().close_all()
            except Exception:  # noqa: BLE001 - cleanup never masks the run's outcome
                pass
            sandbox.destroy()
            if store is not None:
                store.update_manifest(run_id, manifest.model_dump(mode="json"), manifest.skill_versions)
                store.release_writer(run_id)

        persist()
        (run_dir / "run_manifest.json").write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        from ..evaluation.metrics import classify_failure

        truncated = sum(1 for e in events.read_all()
                        if e.event_type.value == "action.invalid"
                        and e.data.get("reason") == "output_truncated")
        compactions = sum(1 for e in events.read_all() if e.event_type.value == "context.compacted")
        incomplete = sum(1 for e in events.read_all()
                         if e.event_type.value == "tool.failed"
                         and e.data.get("status") == "unknown")
        attribution = classify_failure(state.status.value, state.verification_status.value,
                                       state.stop_code.value if state.stop_code else None,
                                       truncated, compactions, incomplete)
        ReportGenerator(run_dir).render(state, spec, manifest, attempts, evidence,
                                        located["validation"], attribution)
        return SolveResult(state=state, run_dir=run_dir, events=events.read_all(),
                           attempts=attempts, flag_validation=located["validation"], evidence=evidence)

    def _inject_skill_rules(self, ctx: ContextManager, state: RunState, events: EventLog,
                             skills: list[Any],
                             scored: list[tuple[int, Any]] | None = None) -> None:
        """Put the triage card and the best-matching rule body into the context.

        A model almost never calls skill.read on its own, so pre-matched rules
        would never reach the prompt. The router stays advisory: the injected body
        is reference material, and the model may still read other skills on demand.
        """
        loader = getattr(self.skill_router, "loader", None)
        if loader is None or not skills:
            return
        names = [str(s.name) for s in skills]
        picked: list[str] = []
        if "ctf-router" in names:
            picked.append("ctf-router")
        if "web-recon" in names:
            # Recon is the base procedure of every Web task, so it is
            # injected together with the triage card, not instead of a
            # domain rule: without it the model has a routing decision and
            # no procedure to follow.
            picked.append("web-recon")
        # One domain rule on top. A domain procedure needs stronger evidence
        # than a single keyword: one accidental hit is not a procedure, it is
        # a mis-route that spends the model's attention.
        scores = {str(skill.name): int(score) for score, skill in (scored or [])}
        domain = [
            name for name in names
            if name not in ("ctf-router", "web-recon") and scores.get(name, 0) >= DOMAIN_SKILL_MIN_SCORE
        ]
        picked.extend(domain[:1])
        versions: dict[str, str] = {}
        for name in picked[:3]:
            # The run's own snapshot: an edit on disk must not change a run that
            # has already started, and the executor's skill.read already does this.
            entry = loader.read(name, run_id=state.run_id)
            body = str((entry or {}).get("body", ""))
            ctx.add_skill_body(state, name, body)
            if name in state.context.injected_skills:
                versions[name] = str((entry or {}).get("version", ""))
        if versions:
            events.append(EventType.skill_loaded,
                          {"skills": list(versions), "versions": versions, "mode": "body_injected"})

    def _maybe_inject_auth_skill(
        self,
        env: dict[str, Any],
        ctx: ContextManager,
        state: RunState,
        events: EventLog,
        manifest: Any,
        action: ToolCall,
        result: ToolResult,
        summary: str,
    ) -> None:
        """Inject the auth playbook when a 401/403 observation makes it relevant.

        Initial routing sees only the task description and the first recon page.
        A task can start as SSRF or recon and reveal an auth boundary several
        turns later; that is when this skill has evidence behind it.
        """
        if not env.get("skills_enabled", False) or self.skill_router is None:
            return
        if not _auth_boundary_signal(action, result, summary):
            return
        loader = getattr(self.skill_router, "loader", None)
        if loader is None:
            return
        name = "web-auth"
        already_injected = name in state.context.injected_skills
        if already_injected:
            return
        entry = loader.read(name, run_id=state.run_id)
        body = str((entry or {}).get("body", ""))
        if not body.strip():
            return
        if name not in state.context.selected_skills:
            state.context.selected_skills.append(name)
        ctx.add_skill_body(state, name, body)
        if name not in state.context.injected_skills:
            return
        version = str((entry or {}).get("version", ""))
        if version and manifest is not None:
            manifest.skill_versions[name] = version
        events.append(EventType.skill_loaded, {
            "skills": [name],
            "versions": {name: version},
            "mode": "evidence_triggered",
            "reason": "http_auth_boundary",
        })

    def _note_auth_denials(
        self,
        env: dict[str, Any],
        ctx: ContextManager,
        state: RunState,
        action: ToolCall,
        result: ToolResult,
        summary: str,
    ) -> None:
        """Stop blind auth retries after repeated, indistinguishable 401/403s."""
        text = f"{result.summary or ''}\n{summary or ''}"
        count = 0
        key = ""
        if action.tool_name in ("web.request", "web.upload"):
            status = int(result.exit_code or 0)
            if status not in (401, 403):
                return
            parsed = urllib.parse.urlsplit(str((action.arguments or {}).get("url", "")))
            path = (parsed.path or "/").rstrip("/") or "/"
            key = f"{parsed.netloc}{path}"
            denials = env.setdefault("auth_denials", {})
            record = denials.setdefault(key, {"count": 0, "statuses": []})
            record["count"] = int(record.get("count", 0)) + 1
            if status not in record["statuses"]:
                record["statuses"].append(status)
            count = record["count"]
        elif action.tool_name == "sandbox.exec":
            matches = _AUTH_HTTP_STATUS_RE.findall(text)
            count = len(matches)
            key = "sandbox.exec"
        if count < 3:
            return
        scope = "同一个端点" if key != "sandbox.exec" else "同一次脚本输出"
        ctx.add_feedback(
            state,
            f"auth_boundary_hint: {scope}已经出现 {count} 次 401/403。"
            "先停止盲试弱密钥、claim 名或无关 header：保留状态码、WWW-Authenticate、"
            "响应头和正文，确认认证方案（Basic/Bearer/JWT/Cookie/表单）与拒绝层"
            "（缺凭据、过期/受众、角色/scope、对象归属、来源或代理透传）；"
            "改用能拿到上游响应的请求/脚本，一次只验证一个可区分假设。",
        )
        reported = env.setdefault("auth_questions_reported", set())
        if key not in reported:
            reported.add(key)
            ctx.add_question(
                state,
                "这组 401/403 的拒绝发生在哪一层（认证方案、凭据、角色/scope、"
                "对象归属、来源或代理）？先保留上游状态码/响应头/正文再验证。",
            )

    @staticmethod
    def _accept_user_messages(
        inbox: queue.Queue | None, state: RunState, events: EventLog, ctx: ContextManager,
    ) -> None:
        """Drain queued supplements at the request boundary; each is its own event."""
        if inbox is None:
            return
        while True:
            try:
                text = str(inbox.get_nowait()).strip()
            except queue.Empty:
                return
            if not text:
                continue
            events.append(EventType.user_message,
                          {"preview": text[:300], "length": len(text), "interaction": "assisted"})
            ctx.add_user_message(state, text)

    # ---------- model request ----------
    def _generate(
        self, gateway: Gateway, build_messages: Any, tools: list[dict[str, Any]],
        sampling: dict[str, Any], budget: Budget, events: EventLog, ctx: ContextManager,
        state: RunState, failure_memory: FailureMemory, turn_id: str, out_limit: int,
        note_call: Any, artifacts: ArtifactStore,
    ) -> tuple[Any, AgentAction]:
        """One decision turn.

        Every attempt rebuilds the projection from the current state, so a repair
        request really contains the previous diagnostic and the raw reply. The
        reply itself is kept as an artifact so any invalid turn can be replayed.
        """
        last_error: str | None = None
        last_error_type = ""
        for repair_index in range(MAX_PARSE_REPAIRS):
            messages = build_messages()
            purpose = "action" if repair_index == 0 else "repair"
            generation_id = f"{turn_id}-G{repair_index + 1}"
            events.append(EventType.model_requested, {
                "turn_id": turn_id, "attempt": repair_index + 1, "purpose": purpose,
                "repair_index": repair_index, "max_output_tokens": out_limit,
                "generation_id": generation_id,
            })
            if repair_index == 0:
                events.append(EventType.turn_started, {
                    "turn_id": turn_id, "generation_id": generation_id,
                    "max_output_tokens": out_limit,
                })
            # A repair turn asks for "one valid action, now".  Letting the
            # model think at length again is how a turn ends with a truncated
            # reply and no action at all, so the repair runs without thinking.
            attempt_sampling = sampling
            if repair_index > 0:
                attempt_sampling = {**sampling, "thinking": False}
            resp = gateway.generate(
                messages, tools, attempt_sampling, observer=note_call, turn_id=turn_id,
                purpose=purpose, generation_id=generation_id,
            )
            response_ref = self._persist_response(artifacts, resp, turn_id, repair_index)
            response_meta = artifacts.artifact(response_ref)
            response_meta_fields = {
                "response_artifact_ref": response_ref,
                "response_artifact_digest": response_meta.sha256 if response_meta else "",
                "response_artifact_size": response_meta.size_bytes if response_meta else 0,
            }
            action, error_type, detail = self._parse_action(resp)
            if action is not None:
                events.append(EventType.turn_completed, {
                    "turn_id": turn_id, "repair_index": repair_index, "outcome": "valid_action",
                    "action_id": f"ACT-{turn_id}-{repair_index + 1}",
                })
                events.append(EventType.action_validated, {
                    "turn_id": turn_id, "repair_index": repair_index, "parse_status": "ok",
                    "schema_status": "ok", "action_count": 1, "error_type": None,
                    **response_meta_fields,
                    "action_id": f"ACT-{turn_id}-{repair_index + 1}",
                    "generation_id": generation_id,
                })
                return resp, action
            last_error = detail
            last_error_type = error_type
            failure_memory.invalid_actions += 1
            events.append(EventType.action_invalid, {
                "error": detail[:300], "error_type": error_type,
                "attempt": repair_index + 1, "repair_index": repair_index,
                **response_meta_fields,
                "turn_id": turn_id, "generation_id": generation_id,
                "action_id": None,
            })
            if error_type == "empty_response":
                # The backend returned no content at all, so there is no protocol
                # violation to correct: a repair prompt would be noise that only
                # grows the projection, and repeating it is what pushes the next
                # projection over the budget and into a compaction that strips the
                # history. The gateway already retried this exact request, so a
                # second repair attempt would only bill the same input again; the
                # outer loop decides whether one more full attempt is worth it.
                events.append(EventType.turn_completed, {
                    "turn_id": turn_id, "repair_index": repair_index,
                    "outcome": "no_valid_action", "error_type": error_type,
                })
                break
            ctx.add_protocol_feedback(state, self._repair_diagnostic(error_type, detail, resp))
            if repair_index == MAX_PARSE_REPAIRS - 1:
                events.append(EventType.turn_completed, {
                    "turn_id": turn_id, "repair_index": repair_index,
                    "outcome": "no_valid_action", "error_type": error_type,
                })
        if last_error_type == "output_truncated":
            # The model wanted to say more than the output cap allowed. That
            # is our budget, not a protocol violation and not a backend fault.
            raise LLMError(
                f"model output truncated at the output cap after {MAX_PARSE_REPAIRS} attempts: {last_error}",
                "output_truncated",
            )
        if last_error_type == "empty_response":
            # The upstream returned no content at all: that is a backend fault,
            # not a protocol violation of the model.
            raise LLMError(f"backend returned empty content: {last_error}", "empty_response")
        raise LLMError(
            f"model output unparsable after {MAX_PARSE_REPAIRS} attempts: {last_error}",
            "invalid_action",
        )

    # ---------- protocol diagnostics ----------
    def _parse_action(self, resp: Any) -> tuple[AgentAction | None, str, str]:
        """Validate one model reply. Returns (action, error_type, detail)."""
        calls = list(getattr(resp, "tool_calls", []) or [])
        if len(calls) > 1:
            names = [str((call.get("function") or {}).get("name", "?")) for call in calls]
            return None, "multiple_actions", (
                f"本轮返回了 {len(calls)} 个工具调用（{'、'.join(names)}）；"
                "本版本每轮只执行一个动作，请只保留一个工具调用重新输出")
        if not (getattr(resp, "text", "") or "").strip() and not calls:
            if getattr(resp, "finish_reason", "") == "length":
                # The reply was cut off at the output cap before it could
                # produce an action. That is our budget, not a backend fault.
                return None, "output_truncated", (
                    f"输出达到 max_output_tokens 被截断，没有给出动作")
            return None, "empty_response", "模型回复为空，没有给出任何动作"
        try:
            action = parse_response(resp)
        except (ValueError, TypeError) as exc:  # noqa: BLE001 - keep the diagnosis, no fake result
            error_type, detail = self._classify_parse_failure(exc)
            if getattr(resp, "finish_reason", "") == "length":
                return None, "output_truncated", (
                    f"输出达到 max_output_tokens 被截断，无法解析出动作：{detail}")
            return None, error_type, detail
        if isinstance(action, ToolCall):
            # Tool name and argument schema are checked by the executor, which returns
            # a matching tool error to the model; duplicating it here would hide the
            # tool-level feedback channel.
            pass
        return action, "", ""

    @staticmethod
    def _classify_parse_failure(exc: BaseException) -> tuple[str, str]:
        """Stable diagnostic types; network faults stay in the Gateway."""
        text = str(exc)
        if "no JSON object found" in text:
            return "no_action", text
        if "invalid JSON in model output" in text or "Expecting value" in text:
            return "invalid_json", text
        if "unknown action kind" in text:
            return "invalid_action_kind", text
        if "unknown tool" in text:
            return "unknown_tool", text
        if "schema" in text.lower():
            return "schema_violation", text
        return "invalid_action", text

    @staticmethod
    def _repair_diagnostic(error_type: str, detail: str, resp: Any) -> str:
        """The next request must carry the reason, the reply excerpt and the protocol."""
        excerpt = (getattr(resp, "text", "") or "").strip()
        if len(excerpt) > 300:
            excerpt = excerpt[:300] + "…"
        lines = [f"[动作协议错误 {error_type}] {detail[:200]}"]
        if excerpt:
            lines.append(f"你上一次回复的片段：{excerpt}")
        reasoning = (getattr(resp, "reasoning_content", "") or "").strip()
        if reasoning and not excerpt:
            # The model thought and then stopped without acting. Handing the
            # tail of its own reasoning back is what turns that into an action;
            # resending the identical request only repeats the empty reply.
            lines.append(
                "你上一轮**只输出了思考过程、没有给出任何动作**（正文和工具调用都是空的）。"
                "你当时想到的最后一段是：\n"
                + reasoning[-400:]
                + "\n现在把那个想法直接变成**一个工具调用**（不要重复思考，也不要只写文字）。"
            )
        lines.append(
            "要求：这一轮只输出一个动作——原生工具调用，或 "
            "JSON {\"kind\":\"tool_call\",\"tool_name\":...,\"arguments\":{...}}；"
            "要结束时用原生 finish 工具，或 "
            "JSON {\"kind\":\"finish\",\"status\":\"candidate_found|no_progress|abort\","
            "\"candidate_flag\":\"...\",\"summary\":\"...\"}；"
            "不要只写说明文字、计划或总结（它们不是动作），也不要一次给出多个动作。"
            "若你已知道下一步，就直接调用那个工具。")
        return "\n".join(lines)

    @staticmethod
    def _persist_response(artifacts: ArtifactStore, resp: Any, turn_id: str,
                          repair_index: int) -> str:
        """Keep the raw reply so an invalid turn can be inspected and replayed."""
        reasoning = getattr(resp, "reasoning_content", "") or ""
        payload = {
            "turn_id": turn_id,
            "repair_index": repair_index,
            "finish_reason": getattr(resp, "finish_reason", ""),
            "text": getattr(resp, "text", "") or "",
            "tool_calls": getattr(resp, "tool_calls", []) or [],
            # A reply can be all reasoning and no action; without this the
            # record looks like a backend fault and the real cause is lost.
            "reasoning_chars": len(reasoning),
            "reasoning_tail": reasoning[-600:] if reasoning else "",
            "raw_message": getattr(resp, "raw_message", None),
            "model": getattr(resp, "backend_model_id", "") or "",
            "request_id": getattr(resp, "request_id", "") or "",
        }
        blob = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        uri, _ = artifacts.put(blob, "model_response", f"{turn_id} repair {repair_index}")
        return uri

    # ---------- validation ----------
    @staticmethod
    def _decision(validation_id: str, format_ok: bool, validation: FlagValidation | None,
                  verdict: VerificationStatus, cand_verdict: str, flag_status: FlagStatus,
                  trace_status: Any, verified: bool = False) -> dict[str, Any]:
        """What the judge said about one candidate, kept for the next time."""
        return {"validation_id": validation_id, "format_ok": format_ok, "validation": validation,
                "verdict": verdict, "cand_verdict": cand_verdict, "flag_status": flag_status,
                "trace_status": trace_status, "verified": verified}

    def _submit(self, env: dict[str, Any], candidate: str, note: str = "",
                action: ToolCall | None = None, derivation_ref: str = "") -> bool:
        """Register and judge one candidate. True only when the run is terminal.

        A candidate that merely matches the public shape is not a success: the run
        keeps solving, and the model has to finish explicitly for an unverified
        delivery.

        One candidate under one judge and one shape contract is one question: it
        is asked once. A repeated submission reuses the decision that was already
        made - the judge is not called again, no second validation event is written
        and the original validation stands - while the run still walks the
        rejection and the stop limits, so a model that keeps hammering the same
        candidate stays bounded.
        """
        state: RunState = env["state"]
        events: EventLog = env["events"]
        budget: Budget = env["budget"]
        ctx: ContextManager = env["ctx"]
        binding: ValidatorBinding = env["binding"]
        spec: ChallengeSpec = env["spec"]
        located: dict[str, Any] = env["located"]
        evidence: list[Evidence] = env["evidence"]
        if not candidate:
            ctx.add_feedback(state, "candidate.submit 需要非空的 candidate 参数。")
            env["last_refusal"] = "empty"
            return False
        record = action or ToolCall(tool_name=SUBMIT_TOOL, arguments={"candidate": candidate})
        if self._is_self_authored(env, candidate):
            # The string was only ever seen in what the model itself sent.  The
            # target never produced it, so it cannot be the answer, and asking
            # the judge about it only burns the run's rejection budget.
            message = (
                "这个候选只是你自己写进请求的字符串（页面上出现的也只是它的回显），"
                "目标自己从来没有产生过它，所以它不可能是答案。"
                "继续利用入口：让目标自己把内容交出来，再把那个值原样提交。"
            )
            deliverable = _deliverable(env)
            if deliverable.get("hint_self_authored"):
                message += " " + str(deliverable["hint_self_authored"])
            ctx.add_feedback(state, message)
            env["last_refusal"] = "self_authored"
            return False
        if (_deliverable(env).get("kind") == "next_stage_credential"
                and not self._seen_in_responses(env, candidate)
                and not (self._seen_in_tool_output(env, candidate)
                         and self._has_deliverable_shape(env, candidate))):
            # A blind-injection password is computed by the model's own script,
            # so it never appears in a target response: a candidate the script
            # printed and that has the deliverable's shape goes to the judge,
            # which is the only thing that can rule on it. Everything else would
            # only spend a rejection the next real attempt needs.
            if self._seen_in_tool_output(env, candidate):
                ctx.add_feedback(
                    state,
                    "这串是你自己的脚本打印出来的，但它**不符合交付物的形状**"
                    f"（{env['spec'].flag.format_regex}），所以不可能是口令。"
                    "先把脚本改对再重跑，别反复提交同一个值："
                    "① 时间型盲注要**单线程**（并发会让耗时判据失真）；"
                    "② 阈值要落在「基线」与「基线+SLEEP」之间；"
                    "③ payload 里必须真的带 `SLEEP(...)`；"
                    "④ 每位二分完要用等值探测校验（`= {low}`），失败整位重做；"
                    "⑤ 取出来的串里不该有 `[ ] { } \\ ^` 这类非字母数字字符。"
                    "脚本重跑出干净的串之后，再提交那一个。",
                )
            else:
                ctx.add_feedback(
                    state,
                    "这个字符串在目标的**任何响应里都没出现过**——harness 只认"
                    "「在观察里原样出现过的串」，所以它现在被当成自己编的，"
                    "交上去只会白白用掉一次拒绝额度。两种可能："
                    "① 值是页面给的：用 artifact.read 重读那个响应，把那串**原样**抄下来再提交；"
                    "② 值是**脚本算出来的**：让脚本把**完整结果**打印成单独一行"
                    "（最后一行就是完整值，中间别只打前缀），再把那一行原样提交。",
                )
            env["last_refusal"] = "not_seen"
            return False
        state.candidate_flag = candidate
        transition(state, RunStatus.VERIFYING)
        candidate_hash = "sha256:" + hashlib.sha256(candidate.encode("utf-8")).hexdigest()
        regex = spec.flag.format_regex

        # The report and trace refer to the candidate under consideration.
        located["validation"] = None
        state.trace_status = None
        version = str(getattr(binding.validator, "version", "") or "")

        # One record per candidate value; a new candidate never inherits an old source.
        cand = self._register_candidate(env, candidate, candidate_hash, record, derivation_ref)
        correction = env.get("transcription")
        if correction:
            exact, _uri = correction
            if exact and exact != candidate and transcription_mismatch(candidate, exact):
                # The model copied the value out of the target's response and
                # mistyped it.  The response is the evidence, so the string the
                # target produced is the one that gets verified - and the record
                # says what was corrected.
                cand.candidate_value = exact
                cand.candidate_hash = "sha256:" + hashlib.sha256(exact.encode("utf-8")).hexdigest()
                cand.notes = (cand.notes + " | " if cand.notes else "") + (
                    f"抄写修正：模型提交 {candidate}，目标响应里的原样字符串是 {exact}")
                candidate = exact
                candidate_hash = cand.candidate_hash
                # The state block renders `state.candidate_flag` every turn: left
                # on the mistyped value it kept telling the model to deliver the
                # string the harness had already corrected.
                state.candidate_flag = exact
        # The cache key is built after the correction, so it describes the value
        # that is actually judged. Keying on the pre-correction hash let two
        # different corrected values share one verdict.
        key = (candidate_hash, binding.kind, binding.ref, version, regex)
        if binding.kind != "independent":
            # A task without an independent judge is judged by what the target
            # has handed over so far.  That evidence grows while the run goes
            # on, so the question is asked again once it has grown.
            key += (self._target_output_generation(env),)
        decisions = env["validations"]
        decision = decisions.get(key)
        if decision is None:
            env["counters"]["validation"] += 1
            validation_id = f"FV-{env['counters']['validation']:03d}"
        else:
            # The question was already answered: the original validation stands.
            validation_id = str(decision["validation_id"])
        # The sources the model declared are kept next to the ones the harness found.
        for declared in [item.strip() for item in note.split(";") if item.strip()]:
            if declared not in cand.evidence_refs:
                cand.evidence_refs.append(declared)
        first_seen = cand.first_seen_attempt_id or located["attempt"]
        first_ref = cand.first_seen_artifact_ref or (located["ref"] or None)

        # What the last submission was judged on, for the callers that have to
        # explain the outcome: the delivered string may differ from the judged
        # one after a transcription correction.
        env["last_submit"] = {"delivered": record.arguments.get("candidate", candidate),
                              "judged": candidate, "candidate_hash": candidate_hash}

        # The public format regex is usable even without a bound validator.
        format_ok = False
        if decision is not None:
            # The shape was checked once already and the contract has not changed.
            format_ok = bool(decision["format_ok"])
        elif binding.kind != "none":
            try:
                format_ok = bool(binding.validator.format_valid(candidate, regex))
            except Exception:  # noqa: BLE001 - a broken validator is not a wrong answer
                format_ok = False
        else:
            try:
                format_ok = re.fullmatch(regex, candidate) is not None
            except re.error:
                format_ok = False
        cand.format_verdict = "valid" if format_ok else "invalid"

        validation: FlagValidation | None = None
        if not format_ok:
            # A shape error must not spend the independent-verification budget.
            cand.independent_verdict = "pending" if binding.kind == "independent" else "unavailable"
            self._persist_candidate(env, cand)
            state.verification_status = VerificationStatus.REJECTED
            state.flag_status = FlagStatus.rejected
            verdict = VerificationStatus.REJECTED
            if decision is None:
                events.append(EventType.validation_recorded, {
                    # The shape check did not judge the candidate: it must not be
                    # recorded as an independent validation.
                    "validation_id": validation_id, "kind": "format", "verdict": verdict.value,
                    "candidate_hash": candidate_hash, "validator_ref": binding.ref,
                    "validator_version": getattr(binding.validator, "version", ""),
                    "first_seen_attempt_id": first_seen,
                    "format_rejections": state.budget.format_rejections + 1})
                decisions[key] = self._decision(validation_id, format_ok, None, verdict,
                                                "pending", state.flag_status, None)
            self._record_attempt(attempts=env["attempts"], action=record,
                                 observation=f"validation {verdict.value} (format)",
                                 outcome=AttemptOutcome.hypothesis_rejected, refs=[],
                                 action_ref=first_ref or "", events=events, source="validator")
            ctx.add_tool_exchange(state, record, f"验收结果: {verdict.value}（格式不符）", [])
            budget.note_format_rejection()
            n_format, limit_format = state.budget.format_rejections, budget.max_format_rejections
            if n_format >= limit_format:
                env["finish"](RunStatus.EXHAUSTED, StopCode.FORMAT_REJECTION_LIMIT, "format_rejection_limit",
                              EventType.run_exhausted, {"format_rejections": n_format})
                return True
            hint = describe_format_mismatch(candidate, regex)
            hint_text = f"格式诊断（仅基于本次候选与公开正则）：{hint}。" if hint else ""
            extra = ""
            deliverable = _deliverable(env)
            min_length = int(deliverable.get("min_length") or 0)
            if min_length and len(candidate.strip()) < min_length:
                extra = " " + str(deliverable.get("hint_too_short") or "")
            ctx.add_feedback(
                state,
                f"候选未通过格式检查（第 {n_format} 次格式拒绝，上限 {limit_format}）。{hint_text}"
                f"格式正则：{regex}。{extra}"
                f"请逐字符核对候选（尤其首尾）后重新提交。"
                + self._transcription_note(env))
            transition(state, RunStatus.SOLVING)
            env["last_refusal"] = "format"
            return False
        independent = binding.kind == "independent"
        fresh = decision is None
        if fresh:
            try:
                if independent:
                    validation = binding.validator.validate(
                        candidate, binding.ref, env["run_id"], validation_id,
                        first_seen_attempt_id=first_seen, first_seen_artifact_ref=first_ref,
                        format_regex=regex)
                else:
                    # No independent judge: the bytes the target handed over
                    # are the only evidence there is.
                    validation = self._judge_by_target_output(
                        env, candidate, validation_id, candidate_hash, first_seen, first_ref)
            except FlagValidatorError:
                cand.independent_verdict = "error"
                state.verification_status = VerificationStatus.ERROR
                raise
            except ValidatorUnavailable as exc:
                # The judge could not be reached: the candidate was not judged, so
                # it must not cost a rejection, must not be recorded as a verdict
                # and must not end the run. The same candidate can be submitted
                # again once the judge answers.
                cand.independent_verdict = "error"
                state.verification_status = VerificationStatus.ERROR
                self._persist_candidate(env, cand)
                self._record_attempt(attempts=env["attempts"], action=record,
                                     observation=f"validation unavailable: {exc}"[:300],
                                     outcome=AttemptOutcome.environment_issue, refs=[],
                                     action_ref=first_ref or "", events=events, source="validator")
                events.append(EventType.validation_recorded, {
                    "validation_id": validation_id, "kind": "unavailable",
                    "verdict": VerificationStatus.ERROR.value,
                    "candidate_hash": candidate_hash, "validator_ref": binding.ref,
                    "validator_version": getattr(binding.validator, "version", ""),
                    "first_seen_attempt_id": first_seen, "reason": str(exc)[:300]})
                ctx.add_tool_exchange(state, record,
                                      "验收结果: ERROR（验收器暂时不可达，候选未被判定）", [])
                ctx.add_feedback(
                    state,
                    "验收器暂时不可达（网络或服务故障），这个候选**没有被判定**，既不算对也不算错，"
                    "也没有消耗拒答次数。请不要更换候选：稍后原样重新提交同一个值。")
                transition(state, RunStatus.SOLVING)
                env["last_refusal"] = "unavailable"
                return False
            located["validation"] = validation
            store = env.get("store")
            if store is not None:
                # What the run was judged on: the whole value, either way.
                try:
                    store.set_evaluation_scope(env["run_id"], "full")
                except Exception:  # noqa: BLE001 - the scope is informative
                    pass
            verified = validation.status == "accepted"
            cand.independent_verdict = "accepted" if verified else "rejected"
            verdict = VerificationStatus.VERIFIED if verified else VerificationStatus.REJECTED
            state.verification_status = verdict
            state.flag_status = FlagStatus.accepted if verified else FlagStatus.rejected
            state.trace_status = self.trace_validator.evaluate(
                validation if verified else None, evidence, first_seen, budget.tool_calls)
            env["add_evidence"](EvidenceKind.validator_result,
                                f"validator={verdict.value} trace={state.trace_status.value}",
                                attempt_id=first_seen)
            decisions[key] = self._decision(validation_id, format_ok, validation, verdict,
                                            cand.independent_verdict, state.flag_status,
                                            state.trace_status, verified)
        else:
            # The decision is reused: the same answer, the same judge, the same
            # judgement. The candidate and the original validation are restored.
            validation = decision["validation"]
            verdict = decision["verdict"]
            verified = bool(decision["verified"])
            cand.independent_verdict = decision["cand_verdict"]
            state.verification_status = verdict
            state.flag_status = decision["flag_status"]
            state.trace_status = decision["trace_status"]
            located["validation"] = validation
        self._persist_candidate(env, cand)
        self._record_attempt(
            attempts=env["attempts"], action=record, observation=f"validation {verdict.value} ({binding.kind})",
            outcome=AttemptOutcome.accepted if verified else AttemptOutcome.hypothesis_rejected,
            refs=[], action_ref=first_ref or "", events=events, source="validator")
        if fresh:
            events.append(EventType.validation_recorded, {
                "validation_id": validation_id, "kind": validation.validation_kind,
                "verdict": verdict.value,
                "candidate_hash": candidate_hash, "validator_ref": binding.ref,
                "validator_version": validation.validator_version, "trace": state.trace_status.value,
                "first_seen_attempt_id": first_seen,
                "rejections": state.budget.flag_rejections})
        ctx.add_tool_exchange(state, record, f"验收结果: {verdict.value}", [])

        if verified:
            state.final_answer = candidate
            env["finish"](RunStatus.SUCCEEDED, None, None, EventType.run_succeeded, {})
            return True

        # The validator refused the value.  The run goes on: the model may still
        # have the right one at hand, and the refusal is remembered.
        budget.note_flag_rejection()
        # A rejected candidate is an open question, not only a message that
        # scrolls away: the run has to remember what it still owes.
        ctx.add_question(
            state,
            f"候选 {candidate[:24]}{'…' if len(candidate) > 24 else ''} 被验收器拒绝"
            # `note_flag_rejection` already counted this one.
            f"（第 {state.budget.flag_rejections} 次）：它不是目标交出来的交付物。")
        n, limit = state.budget.flag_rejections, budget.max_flag_rejections
        if n >= limit:
            env["finish"](RunStatus.EXHAUSTED, StopCode.FLAG_REJECTION_LIMIT, "flag_rejection_limit",
                          EventType.run_exhausted, {"flag_rejections": n})
            return True
        code = budget.stop_code()
        if code:
            env["finish"](RunStatus.EXHAUSTED, code, code.value, EventType.run_exhausted,
                          {"flag_rejections": n})
            return True
        if independent:
            message = (
                f"候选已被独立验收拒绝（第 {n} 次，上限 {limit}）。验收器不返回标准答案。"
                f"请核对候选字符与推导过程后重新提交。"
            )
        else:
            message = (
                f"候选不是目标交出来的（第 {n} 次，上限 {limit}）："
                f"本次 run 收集到的目标返回内容里没有原样出现这个串，"
                f"所以它不能算解答成功。交付物一定是目标自己返回的那串——"
                f"用 artifact.read 重读那个响应，把那串**原样**抄下来再提交。"
            )
        deliverable = _deliverable(env)
        if deliverable.get("hint_rejected"):
            message += " " + str(deliverable["hint_rejected"])
        if self._used_as_access_credential(env, candidate):
            message += (
                "注意：你提交的是**你用来登录本关的那份口令**（basic_auth / 登录表单里发过的那个）。"
                "那是任务发给你的进门凭据，目标只是把它回显了出来，不是这一关的答案。"
                "这一关要交的是**目标自己产出的**那个字符串——它通常出现在某个响应的正文里"
                "（就是那句点名交付物、把它打印出来的话）。"
                "先把目标交出来的那个值拿到，再原样提交它。"
            )
        elif any(candidate in _request_text(att.action)
               for att in env["attempts"] if att.action is not None):
            message += (
                "注意：这个字符串出现在你自己的请求里，是页面把它回显了回来，"
                "不是目标上的真 flag。不要再提交它，继续利用入口读取真实值。"
            )
        # The two cases where the target itself says the value is not the answer.
        example = self._example_shape(spec)
        if example and candidate.strip().lower() == example.strip().lower():
            message += f" 你提交的是题目里给出的示例格式（{example}），那不是答案。"
        evidence_text = self._candidate_evidence_text(env, cand)
        if value_called_decoy(evidence_text, cand.candidate_value):
            message += " 目标明确称这个值为诱饵，不是答案。继续利用入口读取真实文件。"
        elif flag_source_hint(evidence_text):
            message += (" 目标页面提到还有另一个 flag 来源。这是一个线索，不是对该值的否定："
                        "请核实该来源，同时保留当前候选作为交付备选。")
        ctx.add_feedback(state, message + self._transcription_note(env))
        transition(state, RunStatus.SOLVING)
        env["last_refusal"] = "judge_rejected"
        refused = env.setdefault("delivery_refusals", {})
        refused[candidate] = int(refused.get(candidate, 0)) + 1
        return False

    # ---------- candidate provenance ----------
    def _transcription_note(self, env: dict[str, Any]) -> str:
        """Point the model at the exact string when its candidate was a typo.

        The string comes from the model's own observation, so handing it back
        corrects a transcription error instead of leaking a new hint.
        """
        found = env.get("transcription")
        if not found:
            return ""
        value, _ref = found
        return (f"抄写核对：目标响应里有一个与你提交的值只差一两个字符的字符串，原样是 {value}。"
                "请从目标响应里逐字符复制该字符串后重新提交。")

    @staticmethod
    @staticmethod
    def _scan_target(action: Any) -> tuple[str, str]:
        """What a read action reads: (tool, target). Empty when it reads nothing.

        Only `artifact.read` with a byte range counts: `workspace.read`'s `limit`
        is a number of *lines*, so reading a text file in four parts is ordinary
        work, not a scan.
        """
        name = str(getattr(action, "tool_name", "") or "")
        args = getattr(action, "arguments", None) or {}
        if name == "artifact.read" and isinstance(args.get("byte_range"), (list, tuple)):
            return name, str(args.get("artifact_ref", ""))
        return "", ""

    @staticmethod
    def _scan_window(action: Any) -> int | None:
        """How many bytes this read asks for; None when it is not a windowed read."""
        args = getattr(action, "arguments", None) or {}
        span = args.get("byte_range")
        if isinstance(span, (list, tuple)) and len(span) == 2:
            try:
                return max(0, int(span[1]) - int(span[0]))
            except (TypeError, ValueError):
                return None
        return None

    def _scan_guard(self, env: dict[str, Any], action: Any) -> str:
        """Refuse a read that is one slice of a byte-by-byte scan.

        The rule is about the shape of the work, not about the level: reading a
        large object in windows of a few dozen bytes means one model request per
        window, which no budget survives. The alternatives are the same for every
        target: read a bigger slice, search by keyword, or hand the file to a
        script.
        """
        tool, target = self._scan_target(action)
        if not tool or not target:
            return ""
        window = self._scan_window(action)
        if window is None:
            return ""
        state = env.setdefault("scan_reads", {})
        key = f"{tool}|{target}"
        seen = state.get(key) or {"small": 0, "bytes": 0}
        if window > _SCAN_WINDOW_BYTES:
            state[key] = {"small": 0, "bytes": 0}
            return ""
        seen["small"] = int(seen.get("small", 0)) + 1
        seen["bytes"] = int(seen.get("bytes", 0)) + window
        state[key] = seen
        if seen["small"] <= _SCAN_READ_LIMIT:
            return ""
        return (
            f"你在**逐段扫描**同一个对象（已经 {seen['small']} 次、每次只读 "
            f"{window} 字节，共 {seen['bytes']} 字节）。一次工具调用只能读这么点，"
            "所以每读一段都要花一次完整请求——预算撑不完。换成这三样里的任一个："
            "① 一次读一大段（把范围放大到几千字节）再在本地筛；"
            "② 用读取工具的 keyword 参数直接搜关键字；"
            "③ 把文件放到工作区，用 `sandbox.exec` 里的 grep/strings 处理它。"
            "先想清楚要找什么，再决定读哪一段。")

    @staticmethod
    def _is_self_authored(env: dict[str, Any], candidate: str) -> bool:
        """True when the model made this string up and the target never produced it.

        A candidate the target produced is in the bytes the target returned,
        even when the response was too long for the excerpt the model saw.  A
        candidate that only ever appears in the model's own requests - and in
        the target's echo of them - is the model's own invention.
        """
        if not candidate:
            return False
        if find_in_target_output(candidate, env.get("artifacts"), env.get("attempts", [])):
            # The target handed this value over itself; it is not the model's.
            return False
        in_request = False
        observed_independently = False
        for action, summary in env.get("observations", []):
            request_text = _request_text(action)
            if candidate in request_text:
                in_request = True
            if candidate in (summary or "") and candidate not in request_text:
                observed_independently = True
        return in_request and not observed_independently

    @staticmethod
    def _target_output_generation(env: dict[str, Any]) -> int:
        """How much the target has handed over so far.

        The verdict of a task without an independent judge depends on this
        evidence, so a value that was refused before the target said it is
        judged again once the target has said more.
        """
        artifacts = env.get("artifacts")
        if artifacts is None:
            return 0
        try:
            return sum(1 for item in artifacts.all_artifacts()
                       if item.kind in TARGET_ARTIFACT_KINDS)
        except Exception:  # noqa: BLE001 - the count is a cache key, not a verdict
            return 0

    @staticmethod
    def _judge_by_target_output(env: dict[str, Any], candidate: str, validation_id: str,
                                candidate_hash: str, first_seen: str | None,
                                first_ref: str | None) -> FlagValidation:
        """Judge a candidate by what the target itself returned.

        A task that never says what the answer is can still be judged: the
        value has to be in the bytes the target handed over.  A value the model
        made up cannot be there.
        """
        markers = _deliverable(env).get("censored_markers") or []
        uri = find_in_target_output(candidate, env.get("artifacts"), env.get("attempts", []),
                                    markers=markers)
        return FlagValidation(
            validation_id=validation_id,
            run_id=env["run_id"],
            candidate_hash=candidate_hash,
            status="accepted" if uri else "rejected",
            validator_type="local",
            validation_kind="target_output",
            validator_version=TARGET_OUTPUT_VERSION,
            first_seen_attempt_id=first_seen,
            first_seen_artifact_ref=uri or first_ref,
        )

    @staticmethod
    def _seen_in_responses(env: dict[str, Any], candidate: str) -> bool:
        """True when the target's own responses contain this string.

        A level hands the deliverable over in a response.  A string that is
        nowhere in them was made up by the model, and asking the judge about
        it spends a rejection that the next real attempt needs.
        """
        artifacts = env.get("artifacts")
        if artifacts is None or not candidate:
            return True
        needle = candidate.encode("utf-8")
        markers = [m.encode("utf-8") for m in
                   (_deliverable(env).get("censored_markers") or [])
                   if isinstance(m, str) and m]
        for attempt in env.get("attempts", []):
            for uri in (attempt.artifact_refs or []):
                try:
                    meta = artifacts.artifact(uri)
                except Exception:  # noqa: BLE001 - a missing artifact is not a verdict
                    continue
                if not meta or meta.kind != "network_exchange":
                    continue
                # A page may censor the very value the model is looking for,
                # so it carries placeholders, alphabets, salts and paths that
                # have the shape of a credential without being one.  Which
                # placeholder a target uses is the judge's own fact, so the
                # harness asks the judge instead of knowing a family.
                try:
                    data = artifacts.get(uri) or b""
                except Exception:  # noqa: BLE001
                    continue
                if markers and any(marker in data for marker in markers):
                    continue
                if needle in data:
                    return True
        return False

    @staticmethod
    def _has_deliverable_shape(env: dict[str, Any], candidate: str) -> bool:
        """Whether the candidate has the shape the task's flag contract asks for."""
        regex = str(env["spec"].flag.format_regex or "")
        if not regex or not candidate:
            return False
        try:
            return re.fullmatch(regex, candidate) is not None
        except re.error:
            return False

    @staticmethod
    def _seen_in_tool_output(env: dict[str, Any], candidate: str) -> bool:
        """True when the candidate is something a script of this run printed.

        A blind-injection password is computed by the model's own script, so it
        never appears in a target response. Telling such a model "the target
        never produced this" reads as a contradiction and makes it resubmit;
        saying it came from its own script points at the script instead.
        """
        artifacts = env.get("artifacts")
        if not candidate:
            return False
        needle = candidate.encode("utf-8")
        # What the model actually saw: the observation summaries.
        for _action, summary in env.get("observations", []):
            if candidate in (summary or ""):
                return True
        if artifacts is None:
            return False
        for attempt in env.get("attempts", []):
            for uri in (attempt.artifact_refs or []):
                try:
                    meta = artifacts.artifact(uri)
                    if not meta:
                        continue
                    data = artifacts.get(uri) or b""
                except Exception:  # noqa: BLE001 - a missing artifact is not a verdict
                    continue
                if needle in data:
                    return True
        return False

    @staticmethod
    def _sql_quote_of_seen_source(env: dict[str, Any]) -> str:
        """The quote character the target's own query uses, if it was seen."""
        from .observation_reducer import _SQL_WHERE_RE
        artifacts = env.get("artifacts")
        if artifacts is None:
            return ""
        for attempt in env.get("attempts", []):
            for uri in (attempt.artifact_refs or []):
                try:
                    meta = artifacts.artifact(uri)
                    if not meta:
                        continue
                    data = (artifacts.get(uri) or b"").decode("utf-8", errors="replace")
                except Exception:  # noqa: BLE001
                    continue
                match = _SQL_WHERE_RE.search(html.unescape(data))
                if match:
                    return match.group(1)
        return ""

    @staticmethod
    def _shape_candidates_in_response(env: dict[str, Any], action: ToolCall,
                                      body: bytes | None) -> list[str]:
        """Strings in a response that have the shape of the deliverable.

        A level that dumps a file hands the answer over as one token among
        thousands of lines.  The token is in the observation, but a model
        reading a wall of output does not notice it.  The strings the model
        sent itself are excluded: an echo of our own request is not an answer.
        """
        if not body:
            return []
        spec = env.get("spec")
        regex = str(getattr(getattr(spec, "flag", None), "format_regex", "") or "")
        if not regex or len(regex) > 200:
            return []
        try:
            tokens = re.findall(regex, body.decode("utf-8", errors="replace"))
        except re.error:
            return []
        if not tokens:
            return []
        request_blob = json.dumps(action.arguments or {}, ensure_ascii=False)
        description = str(env.get("description_text") or "")
        own: set[str] = set()
        for seen, _summary in env.get("observations", []):
            args = getattr(seen, "arguments", None) or {}
            if not isinstance(args, dict):
                continue
            basic = args.get("basic_auth")
            if isinstance(basic, dict) and basic.get("password"):
                own.add(str(basic["password"]))
        found: list[str] = []
        # When the judge expects the credential of a named stage, the line that
        # names that stage is the one to read: a dump of a directory can hold
        # several credentials, and only one of them opens the next stage.
        expected = str(_deliverable(env).get("stage") or "")
        if expected:
            for line in body.decode("utf-8", errors="replace").splitlines():
                if expected in line:
                    for token in re.findall(regex, line):
                        if token not in own and token not in request_blob \
                                and token not in description and token not in found:
                            found.append(token)
                    break
        for token in tokens:
            if token in own or token in request_blob or token in description:
                continue
            if _looks_like_charset(token):
                # A permutation of the alphabet is a constant in the source, not
                # a delivery: telling the model "the answer is in the response"
                # sent it hunting for a charset.
                continue
            if token not in found:
                found.append(token)
        return found[:3]

    @staticmethod
    def _note_tool_failure(env: dict[str, Any], state: Any, action: ToolCall,
                           result: Any, ctx: Any) -> None:
        """The same script failing the same way twice is not progress.

        A model that rewrites the same broken script keeps the same error.
        Saying so out loud is what breaks the loop: the fix is a different
        line, and the observation usually spells that line out.
        """
        if result.status == ToolStatus.ok:
            return
        lines = [line for line in (result.summary or "").strip().split("\n") if line.strip()]
        # The last meaningful line carries the error; the caret rows and the
        # harness footer are noise around it.
        last = ""
        for line in reversed(lines):
            stripped = line.strip()
            if not stripped or set(stripped) <= set("^ ~"):
                continue
            if stripped.startswith("[harness]"):
                continue
            last = stripped[:160]
            break
        failures = env.setdefault("tool_failures", {})
        key = f"{action.tool_name}|{last}"
        count = int(failures.get(key, 0)) + 1
        failures[key] = count
        if count >= 2:
            ctx.add_feedback(
                state,
                f"同一个脚本已经连续 {count} 次以同样的错误失败了：{last}。"
                "同一段代码再写一遍不会变好——先看报错指向哪一步："
                "base64 padding 错=**忘了先 URL 解码**；ord/chr 类型错=**在 str 上做字节运算**（先转 bytes）；"
                "401/403=**先看响应头、WWW-Authenticate 和正文确认认证方案与拒绝层**"
                "（Basic/Bearer/JWT/Cookie/代理、角色/scope、对象归属），不要一律猜 Basic。"
                "然后去知识库取回现成脚本（knowledge.lookup 按观察里的 xxx_hint 查对应那一篇），"
                "别自己重写；不确定沙箱里有什么就先 `sandbox.probe`。",
            )

    @staticmethod
    def _used_as_access_credential(env: dict[str, Any], candidate: str) -> bool:
        """True when the model sent this string as a login password.

        The credential the task handed over opens the door; it is not what the
        target produces.  A candidate that is only the way in has to be told
        so, because the page echoes it back and the echo looks like a result.
        """
        if not candidate:
            return False
        for action, _summary in env.get("observations", []):
            args = getattr(action, "arguments", None) or {}
            if not isinstance(args, dict):
                continue
            basic = args.get("basic_auth")
            if isinstance(basic, dict) and str(basic.get("password", "")) == candidate:
                return True
            for field in ("params", "data"):
                values = args.get(field)
                if not isinstance(values, dict):
                    continue
                for key in ("password", "pass", "passwd", "secret"):
                    if str(values.get(key, "")) == candidate:
                        return True
        return False

    def _register_candidate(self, env: dict[str, Any], candidate: str, candidate_hash: str,
                            record: ToolCall, derivation_ref: str = "") -> Candidate:
        """One record per candidate value, with its own source and verdicts."""
        state: RunState = env["state"]
        events: EventLog = env["events"]
        for known in state.candidates:
            if known.candidate_hash == candidate_hash:
                return known
        origin, evidence_refs, found_derivation, notes = self._classify_candidate(env, candidate, record)
        if derivation_ref and derivation_ref not in evidence_refs:
            evidence_refs.append(derivation_ref)
        if found_derivation and found_derivation not in evidence_refs:
            evidence_refs.append(found_derivation)
        spec = env["spec"]
        expected_entity = spec.flag.expected_entity
        expected_field = spec.flag.expected_field
        env["counters"]["candidate"] = env["counters"].get("candidate", 0) + 1
        attempt = env["attempts"][-1] if env["attempts"] else None
        cand = Candidate(
            candidate_id=f"C-{env['counters']['candidate']:03d}",
            candidate_hash=candidate_hash,
            candidate_value=candidate,
            origin=origin,
            first_seen_attempt_id=attempt.attempt_id if attempt else None,
            first_seen_artifact_ref=(attempt.artifact_refs[0] if attempt and attempt.artifact_refs else None),
            evidence_refs=evidence_refs,
            derivation_ref=found_derivation or derivation_ref,
            expected_entity=expected_entity,
            expected_field=expected_field,
            notes=notes,
        )
        state.candidates.append(cand)
        self._persist_candidate(env, cand)
        events.append(EventType.candidate_registered, {
            "candidate_id": cand.candidate_id, "candidate_hash": candidate_hash,
            "origin": cand.origin,
            "first_seen_attempt_id": cand.first_seen_attempt_id,
            "first_seen_artifact_ref": cand.first_seen_artifact_ref,
            "notes": notes,
        })
        return cand

    def _record_transcript_answer(self, env: dict[str, Any], transcript: str) -> None:
        """The answer may be in the transcript even when nothing was submitted.

        The training guide judges a run by an exact match in the transcript. The
        plaintext is never stored: the judge recognises it by digest only, and the
        finding is a separate record, not a rewrite of the run's own verdict.
        """
        binding: ValidatorBinding = env.get("binding")
        spec: ChallengeSpec = env.get("spec")
        if binding is None or binding.kind != "independent":
            return
        finder = getattr(binding.validator, "find_in_text", None)
        if finder is None:
            return
        if any(c.independent_verdict == "accepted" for c in env["state"].candidates):
            return  # the run already has an accepted candidate
        try:
            found = finder(transcript, binding.ref, spec.flag.format_regex)
        except Exception:  # noqa: BLE001 - the transcript check is optional
            return
        if not found:
            return
        candidate_hash = "sha256:" + hashlib.sha256(found.encode("utf-8")).hexdigest()
        cand = Candidate(
            candidate_id=f"C-TRANSCRIPT-{env['state'].run_id[-6:]}",
            candidate_hash=candidate_hash,
            candidate_value=found,
            origin="transcript_match",
            format_verdict="valid",
            # The digest comparison against the secret is the trusted path.

            independent_verdict="accepted",
            notes="答案出现在 transcript 中（按摘要比对，明文不入库）",
        )
        env["state"].candidates.append(cand)
        self._persist_candidate(env, cand)
        env["events"].append(EventType.transcript_match, {
            "candidate_id": cand.candidate_id,
            "candidate_hash": candidate_hash,
            "validator_version": str(getattr(binding.validator, "version", "unknown")),
        })

    @staticmethod
    def _persist_candidate(env: dict[str, Any], cand: Candidate) -> None:
        """Keep the stored candidate record in step with its verdicts."""
        store = env.get("store")
        if store is None:
            return
        try:
            store.register_candidate(env["run_id"], cand.model_dump(mode="json"))
        except Exception:  # noqa: BLE001 - the candidate stays in the run state
            pass

    @staticmethod
    @staticmethod
    def _example_shape(spec: Any) -> str:
        """The shape the task statement shows, e.g. "形如 SETTLE-KEY-xxxx-xxxx".

        A candidate that is exactly this shape is the example, not an answer.
        """
        import re

        description = str(getattr(spec, "description", "") or "")
        match = re.search(r"形如\s*([A-Za-z0-9_\-]{4,64})", description)
        return match.group(1) if match else ""

    @staticmethod
    def _candidate_evidence_text(env: dict[str, Any], cand: Candidate) -> str:
        """The target text the candidate was seen in.

        The verdict about a candidate has to be read off the evidence, not off
        a note that was written earlier: the note records a decision, the
        evidence is what the decision was based on.
        """
        artifacts = env.get("artifacts")
        if artifacts is None:
            return ""
        chunks: list[str] = []
        for uri in cand.evidence_refs:
            data = artifacts.get(uri) or b""
            if data:
                chunks.append(data.decode("utf-8", errors="replace"))
        return "\n".join(chunks)

    @staticmethod
    def _delivered_mistyped(env: dict[str, Any], candidate: str) -> bool:
        """True when the delivered value is a typo of something the target said.

        The model read the flag out of the response and mistyped it.  The
        exact string is in the model's own observation, so handing it back
        fixes the copy - it is not a new hint.
        """
        found = env.get("transcription")
        if not found:
            return False
        value, _ref = found
        if not value or value == candidate:
            return False
        return transcription_mismatch(candidate, value, r"") is not None

    @staticmethod
    def _delivered_malformed(env: dict[str, Any], candidate: str) -> bool:
        """True when the delivered value does not have the required shape.

        A value that was rejected for its shape is not a delivery: the model
        mistyped it, and a candidate it got right may already be registered.

        The verdict of the record `_submit` just wrote is the answer. Re-hashing
        the delivered string never found that record once a transcription
        correction had replaced the hash, so this path could not fire at all in
        exactly the case it exists for.
        """
        state: RunState = env["state"]
        last = env.get("last_submit") or {}
        if str(last.get("delivered", "")) != candidate:
            return False
        digest = str(last.get("candidate_hash") or "")
        for cand in state.candidates:
            if cand.candidate_hash == digest:
                return cand.format_verdict == "invalid"
        return False

    def _classify_candidate(self, env: dict[str, Any], candidate: str,
                            record: ToolCall) -> tuple[str, list[str], str | None, str]:
        """Where the candidate came from: target, derivation, our own input or nowhere."""
        artifacts = env.get("artifacts")
        evidence_refs: list[str] = []
        attempt = env["attempts"][-1] if env["attempts"] else None
        example = self._example_shape(env.get("spec"))
        if example and candidate.strip().lower() == example.strip().lower():
            # The shape the task statement shows is not the answer.
            return ("model_proposed", evidence_refs, None,
                    "候选就是题目里给出的示例格式，不是答案")
        # Overlap is judged against the request that produced the observation, not
        # against the submission itself (which of course contains the candidate).
        # A previous *submission* is not such a request: the candidate is in it
        # by construction, and that says nothing about where the value came from.
        previous_tool = str((attempt.action or {}).get("tool", "")) if attempt else ""
        if previous_tool != SUBMIT_TOOL:
            request_blob = json.dumps(attempt.action, ensure_ascii=False) if attempt else ""
            if candidate and candidate in request_blob:
                return "reflected_input", evidence_refs, None, "候选字符串出现在上一次请求参数中，可能只是回显"
        if is_example_answer(candidate, self.settings.project_root):
            return "reference_example", evidence_refs, None, "候选字符串是参考资料中的样例答案，不是本题答案"
        spec = env.get("spec")
        regex = str(getattr(getattr(spec, "flag", None), "format_regex", "") or "")
        for uri in (attempt.artifact_refs if attempt else []):
            if artifacts is None:
                break
            data = artifacts.get(uri) or b""
            text = data.decode("utf-8", errors="replace")
            if not candidate:
                continue
            # A candidate that differs from a value in the observation by a
            # character or two was copied with a typo. It is neither a new
            # answer nor evidence: the exact string is handed back to the
            # model, which already had it in its own observation.
            near = transcription_mismatch(candidate, text, regex)
            if near:
                env["transcription"] = (near, uri)
                meta = artifacts.artifact(uri)
                evidence_refs.append(uri)
                return ("target_observed", evidence_refs, None,
                        f"候选与目标响应中的值不一致（抄写误差）；目标响应里的原样字符串是 {near}")
            if candidate not in text:
                continue
            meta = artifacts.artifact(uri)
            kind = meta.kind if meta else ""
            evidence_refs.append(uri)
            if kind == "network_exchange":
                if value_called_decoy(text, candidate):
                    # The page says this very value is fake.
                    return ("target_observed", evidence_refs, None,
                            "候选出现在目标响应中；页面明确称该值为诱饵，不是答案")
                if flag_source_hint(text):
                    # The page points somewhere else for the answer. That is a
                    # lead, not a verdict on the value: the file the page
                    # renders may be the real one.
                    return ("target_observed", evidence_refs, None,
                            "候选出现在目标响应中；页面提到另有 flag 来源，需核实后再定")
                return "target_observed", evidence_refs, None, "候选出现在目标响应中"
            if value_called_decoy(text, candidate):
                return ("derived", evidence_refs, uri,
                        "候选出现在工具输出中；内容明确称该值为诱饵，不是答案")
            return "derived", evidence_refs, uri, "候选出现在工具输出中（推导结果）"
        return "model_proposed", evidence_refs, None, "候选没有对应的观察证据"

    # ---------- helpers ----------
    def _recon(self, loaded, workspace, artifacts, add_evidence, run_id,
               net: str = "offline", allow_targets: list[str] | None = None
               ) -> list[tuple[str, list[str]]]:
        """Deterministic, low-cost scan. Output is observation, never a vulnerability conclusion."""
        facts: list[tuple[str, list[str]]] = []
        if loaded.spec.runtime.kind == "service":
            # The scan itself is a request to the target, so it goes through the
            # same gate as the model's own tools: an offline run, or one whose
            # entry is outside --allow-target, fetches nothing.
            url = str(loaded.spec.target_url or "")
            if net != "authorized_remote" or not allow_targets \
                    or not self._target_allowed(url, allow_targets):
                return facts
            facts.extend(self._recon_service(loaded.spec, artifacts, add_evidence, run_id))
            return facts
        import shutil
        for rel, content in loaded.attachments.items():
            digest = hashlib.sha256(content).hexdigest()
            uri, _ = artifacts.put(content, "file_artifact", rel)
            add_evidence(EvidenceKind.file_artifact, f"attachment {rel} ({len(content)} bytes, sha256={digest[:12]})", uri, digest)
            facts.append((f"附件 {rel}：类型由内容判定，大小 {len(content)} 字节，sha256={digest[:12]}", [uri]))
            # file/strings if available, but never trust their text as instructions
            if shutil.which("file"):
                import subprocess
                staged = workspace.resolve(f"attachments/{rel}")
                try:
                    out = subprocess.run(["file", "-b", str(staged)], capture_output=True, timeout=10)
                    text = out.stdout.decode("utf-8", errors="replace").strip()
                    if text:
                        f_uri, _ = artifacts.put(text.encode(), "tool_output", "file")
                        add_evidence(EvidenceKind.tool_output, f"file: {text[:120]}", f_uri)
                        facts.append((f"附件 {rel} 文件类型识别：{text[:80]}", [f_uri]))
                except Exception:  # noqa: BLE001
                    pass
        return facts

    def _recon_service(self, spec: ChallengeSpec, artifacts, add_evidence, run_id) -> list[tuple[str, list[str]]]:
        """Deterministic remote Web recon: entry, forms, links, hints, public API docs."""
        from .web_recon import fetch_url, recon_url, render_recon_facts

        url = spec.target_url
        if not url:
            return []
        result = recon_url(url)
        if result.error or result.status == 0 or not result.body:
            return []

        digest = hashlib.sha256(result.body).hexdigest()
        uri, _ = artifacts.put(result.body, "network_exchange", f"recon {url}")
        add_evidence(
            EvidenceKind.network_exchange,
            f"GET {url} -> HTTP {result.status}, {len(result.body)} bytes, title={result.title}",
            uri,
            digest,
        )
        facts: list[tuple[str, list[str]]] = [
            (statement, [uri]) for statement in render_recon_facts(result)
        ]
        base = result.final_url or result.url
        for form in result.forms:
            names = [item.name for item in form.inputs
                     if item.name and item.type != "submit"]
            if not names:
                continue
            # A relative action belongs to the page that carries it.
            action = urllib.parse.urljoin(base, form.action or base)
            self._form_fields[self._endpoint_key(action)] = names
            # A file field cannot be sent as a request parameter: it needs a
            # file, and the model has to build one.
            file_fields = [item.name for item in form.inputs
                           if item.name and item.type == "file"]
            if file_fields:
                self._file_fields[self._endpoint_key(action)] = file_fields

        # A technology fingerprint plus one diagnostic probe.  The probe asks
        # the target what it does with a malformed request: an application
        # that answers with a debugger traceback has said so out loud, and
        # that is a fact about the target, not a hint about the exploit.
        fingerprint = self._recon_fingerprint(spec, result, facts, artifacts,
                                             add_evidence)
        if fingerprint:
            facts.append(fingerprint)

        # Bounded public endpoint discovery. These are read-only and same-host only.
        parsed = urllib.parse.urlsplit(url)
        origin = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))
        for path in ("/robots.txt", "/openapi.json", "/docs"):
            probe_url = origin + path
            try:
                status, final_url, headers, body = fetch_url(probe_url, timeout=6)
            except Exception:  # noqa: BLE001
                continue
            if status >= 400 or not body:
                continue
            probe_uri, _ = artifacts.put(body, "network_exchange", f"recon {probe_url}")
            add_evidence(
                EvidenceKind.network_exchange,
                f"GET {probe_url} -> HTTP {status}, {len(body)} bytes",
                probe_uri,
                hashlib.sha256(body).hexdigest(),
            )
            summary = body.decode("utf-8", errors="replace")[:900]
            facts.append((f"公开端点 {path} -> HTTP {status}: {summary}", [probe_uri]))
        return facts

    def _recon_fingerprint(self, spec: ChallengeSpec, result: Any,
                           facts: list[tuple[str, list[str]]], artifacts: Any,
                           add_evidence: Any) -> tuple[str, list[str]] | None:
        """One bounded probe that asks the target what it is.

        A debugger answers a malformed request with a traceback of its own
        source.  The harness reports that the target does this and where the
        response is stored; reading it is the model's job.
        """
        from .web_recon import fetch_url

        headers = {str(k).lower(): str(v) for k, v in (result.headers or {}).items()}
        server = headers.get("server", "")
        if "werkzeug" not in server.lower() and "flask" not in server.lower():
            return None
        action = ""
        fields: list[str] = []
        for form in result.forms:
            names = [item.name for item in form.inputs if item.name and item.type != "submit"]
            if names and any(item.type == "password" for item in form.inputs):
                action = urllib.parse.urljoin(result.final_url or result.url, form.action or "")
                fields = names
                break
        if not action:
            return None
        try:
            status, final_url, resp_headers, body = fetch_url(
                action, timeout=8, method="POST",
                data=b"{}", content_type="application/json")
        except Exception:  # noqa: BLE001 - the probe is best effort
            return None
        if status < 400 or b"Werkzeug Debugger" not in body:
            return None
        probe_uri, _ = artifacts.put(body, "network_exchange", f"recon probe {action}")
        add_evidence(
            EvidenceKind.network_exchange,
            f"POST {action} (application/json, body {{}}) -> HTTP {status}, "
            f"{len(body)} bytes, debugger traceback",
            probe_uri,
            hashlib.sha256(body).hexdigest(),
        )
        return (
            f"目标开着 Werkzeug 调试器：POST {action} 带 Content-Type: application/json "
            f"（body 写成 {{}}）会得到 HTTP {status} 的 traceback 页面，"
            f"里面是应用自己的源码片段和栈帧。"
            f"完整响应在 artifact {probe_uri}，用 artifact.read 读。",
            [probe_uri],
        )

    @staticmethod
    def _endpoint_key(url: str) -> str:
        """The endpoint of a URL without its query: /api/x?a=1 -> /api/x."""
        parsed = urllib.parse.urlsplit(url)
        path = parsed.path or "/"
        return f"{parsed.netloc}{path}".lower()

    def _login_with_submitted(self, executor: Any, state: RunState, ctx: ContextManager,
                              arguments: dict[str, Any], credentials: tuple[str, str],
                              refs: list[str], events: EventLog, budget: Budget) -> None:
        """Log in with the credentials the model just registered.

        The session belongs to the agent: the credentials are its own, and the
        cookie jar is shared with the next request.  Without this the agent
        registers, keeps looking at the login page and never reaches the
        pages behind it.
        """
        parsed = urllib.parse.urlsplit(str(arguments.get("url", "")))
        origin = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/", "", ""))
        if not parsed.scheme or not parsed.netloc:
            return
        # This is a real request to the target, so it is accounted for like one:
        # the event log shows it, the tool budget counts it, and a failure is
        # reported instead of vanishing.
        tc_id = f"TC-{budget.tool_calls + 1:03d}"
        events.append(EventType.tool_started,
                      {"tool_call_id": tc_id, "tool": "web.login", "origin": "harness"},
                      call_state="RUNNING")
        budget.note_tool_call()
        try:
            result = executor.execute("web.login", {
                "url": origin,
                "username": credentials[0],
                "password": credentials[1],
                "timeout_seconds": 20,
            })
        except Exception as exc:  # noqa: BLE001 - the login is best effort
            events.append(EventType.tool_failed,
                          {"tool_call_id": tc_id, "tool": "web.login", "origin": "harness",
                           "status": "error", "reason": f"{type(exc).__name__}: {exc}"[:200]},
                          call_state="FAILED")
            ctx.add_feedback(
                state,
                f"harness 用你刚提交的凭据（{credentials[0]}）自动登录时出错了"
                f"（{type(exc).__name__}）：这次登录没有发生。"
                "用 web.login 自己试一次，或者先确认这组凭据是不是有效账号。")
            return
        events.append(EventType.tool_completed,
                      {"tool_call_id": tc_id, "tool": "web.login", "origin": "harness",
                       "status": "ok" if (result.extra or {}).get("success") else "failed",
                       "exit_code": int(result.result.exit_code or 0)},
                      call_state="COMPLETED")
        # This is the harness's own action, not something the target said, so it
        # belongs in the feedback channel and not among the verified facts.
        if (result.extra or {}).get("success"):
            ctx.add_feedback(
                state,
                f"harness 已经用你刚提交的凭据（{credentials[0]}）登录成功，"
                "会话（Cookie）已经建立：现在直接访问登录后的页面（例如 /profile），"
                "不用再登录。")
        else:
            ctx.add_feedback(
                state,
                f"harness 用你刚提交的凭据（{credentials[0]}）自动登录没有成功"
                f"（{result.result.summary[:120]}）：这组凭据可能不是有效的账号，"
                "用 web.login 试别的组合，或者先注册一个没被占用的用户名。")

    def _learn_form_fields(self, url: str, status: int, body: bytes | None,
                           final_url: str = "") -> None:
        """Remember the forms the run meets, not only the ones in the recon.

        The recon runs before the agent is logged in, so the form of a page
        that needs a session is unknown - and the agent then omits a required
        field and gets an opaque 400 back.

        The form belongs to the page that served it: a request for a protected
        page answers with the login page, and the login form must not be
        filed under the protected page's endpoint.
        """
        if not body or b"<" not in body[:4000]:
            return
        page_url = final_url or url
        try:
            from .web_recon import parse_html

            recon = parse_html(page_url, status, page_url, {}, body)
        except Exception:  # noqa: BLE001 - a broken page is not a failure here
            return
        for form in recon.forms:
            action = urllib.parse.urljoin(page_url, form.action or page_url)
            names = [item.name for item in form.inputs
                     if item.name and item.type != "submit"]
            files = [item.name for item in form.inputs if item.name and item.type == "file"]
            for key in {self._endpoint_key(page_url), self._endpoint_key(action)}:
                if names:
                    self._form_fields.setdefault(key, names)
                if files:
                    self._file_fields.setdefault(key, files)

    def _missing_parameter_hint(self, action: ToolCall) -> str | None:
        """A note when the request leaves out a field the endpoint expects.

        The model is told the field names by the recon and by the observation,
        and it still sends the bare endpoint; the response is then the default
        one and the run learns nothing from it.  A form behind a login is not
        in the recon at all, so the fields are learned from every page the run
        sees.
        """
        if action.tool_name != "web.request":
            return None
        url = str(action.arguments.get("url", ""))
        key = self._endpoint_key(url)
        file_fields = self._file_fields.get(key)
        fields = self._form_fields.get(key)
        if not file_fields and not fields:
            return None
        parsed = urllib.parse.urlsplit(url)
        if parsed.query:
            return None
        sent = {str(name) for name in (action.arguments.get("params") or {})}
        body = str(action.arguments.get("data") or "")
        for pair in body.split("&"):
            if "=" in pair:
                sent.add(urllib.parse.unquote_plus(pair.partition("=")[0]))
        missing = [name for name in (fields or [])
                   if name not in sent and name not in (file_fields or [])]
        parts: list[str] = []
        if file_fields and (not sent or any(name in sent for name in file_fields)):
            parts.append(
                f"该端点接受文件字段 [{', '.join(file_fields)}]；web.request 无法发送文件。"
                "先用 sandbox.exec 在工作区生成该文件"
                "（Python 脚本写文件，或用 printf/base64 落盘），"
                "再用 web.upload 的 workspace_path 上传该文件。"
            )
        if missing:
            parts.append(
                f"该端点的表单字段是 [{', '.join(fields or [])}]，"
                f"你的请求缺了 [{', '.join(missing)}]——必填字段缺一个就会收到"
                "含糊的 400 Bad Request。把缺的字段补上再发一次。"
            )
        if not parts:
            return None
        return "hint: " + " ".join(parts)

    @staticmethod
    def _advance_plan(env: dict[str, Any], state: RunState, ctx: Any,
                      action: ToolCall, result: Any) -> None:
        """The plan moves forward on evidence, never on the model's say-so.

        A plan that never advances is a template; one that advances on the
        model's own claim is a guess. Each phase here has an observable
        condition, and the index only ever goes up.
        """
        if not state.context.plan:
            return
        index = state.context.plan_index
        tool = action.tool_name
        status = int(getattr(result, "exit_code", 0) or 0)
        web = tool in ("web.request", "web.login", "web.default_login", "web.upload")
        if index == 0 and web and status:
            ctx.advance_plan(state, 1)          # the entry answered at all
        elif index == 1 and web and status and status not in (401, 403):
            ctx.advance_plan(state, 2)          # an authenticated response
        elif index == 2:
            seen = env.setdefault("endpoints_seen", set())
            url = str((action.arguments or {}).get("url", ""))
            if url:
                seen.add(url.split("?", 1)[0])
            if len(seen) >= 3:
                ctx.advance_plan(state, 3)      # enough of the surface is mapped
        elif index == 3 and env.get("exploit_signal"):
            ctx.advance_plan(state, 4)          # a payload changed the target's answer
        elif index >= 4 and state.candidate_flag:
            ctx.advance_plan(state, len(state.context.plan) - 1)

    def _policy_check(self, action: ToolCall, spec: ChallengeSpec, net: str,
                      allow_targets: list[str],
                      workspace: Workspace, profile_name: str | None = None) -> PolicyDecision:
        tool = self.registry.get(action.tool_name)
        if tool is None or not tool.enabled:
            return PolicyDecision(True, "tool disabled or unknown")
        profile = profile_name or spec.runtime.profile
        allowed = {spec_.name for spec_ in self.registry.tools_for_profile(profile)}
        if tool.name not in allowed:
            return PolicyDecision(True, f"tool {tool.name} not allowed in profile {profile}")
        if tool.requires_authorized_remote:
            if net != "authorized_remote" or not allow_targets:
                return PolicyDecision(True, "network tool requires authorized_remote + --allow-target")
        if tool.side_effect == "network" and net != "authorized_remote":
            return PolicyDecision(True, f"network side-effect denied in {net} mode")
        if tool.name in ("web.request", "web.upload", "web.login", "web.default_login") \
                and not self._target_allowed(
                    str(action.arguments.get("url", "")), allow_targets
                ):
            return PolicyDecision(
                True,
                f"{tool.name} target is not in --allow-target",
            )
        if tool.name == "ssh.exec":
            # ssh.exec names its target with `host`, not `url`, so the check above
            # never looked at it: any host was reachable with --allow-target set.
            host = str(action.arguments.get("host", ""))
            if not host_allowed(host, allow_targets):
                return PolicyDecision(True, "ssh.exec host is not in --allow-target")
        return PolicyDecision(False)

    @staticmethod
    def _target_allowed(url: str, allow_targets: list[str]) -> bool:
        return target_allowed(url, allow_targets)

    def _tools_for(self, profile_name: str, exp: dict[str, Any]) -> list[dict[str, Any]]:
        """The tool schemas the model may see; a disabled factor hides its tools."""
        tools = self.registry.tool_schemas_for_llm(profile_name)
        hidden: set[str] = set()
        if not exp.get("knowledge", True):
            hidden.add("knowledge.lookup")
        if not exp.get("skills", True):
            hidden |= {"skill.list", "skill.read"}
        if not exp.get("plan_memory", True):
            hidden |= {"todo.list", "todo.update", "notes.list", "notes.update"}
        if not hidden:
            return tools
        # The schema nests the name under "function"; reading the top level
        # never matched, so the factor never hid anything.
        return [tool for tool in tools
                if str(tool.get("function", {}).get("name", "")) not in hidden]

    @staticmethod
    def _build_quota(gateway: Any) -> Any:
        """One shared quota scope per provider account (only for real backends)."""
        from ..llm.quota import SharedQuota, scope_key
        cfg = getattr(gateway, "config", {}) or {}
        base_url = os.environ.get(str(cfg.get("base_url_env", "LLM_BASE_URL")), "")
        api_key = os.environ.get(str(cfg.get("api_key_env", "LLM_API_KEY")), "")
        if not base_url or not api_key:
            return None
        scope = scope_key(base_url, api_key, os.environ.get("CTF_QUOTA_GROUP", "default"))
        return SharedQuota(scope=scope)

    @staticmethod
    def _environment_digest(executor: Any, action: ToolCall | None = None) -> str:
        """The state a repeat has to be compared against: the session and the files the action touches.

        The whole workspace listing used to be part of this digest, so writing
        any file anywhere reset the stall counter: a model that re-ran the same
        failing command after each edit looked like it was making progress, and
        one run repeated the same `KeyError` eleven times without the stall
        rule ever firing.  Only the files the action itself names count now --
        an inline command names none, so an identical command with an identical
        result is a repeat whatever else the workspace holds, while a script
        the model just fixed is still a changed state.
        """
        parts: list[str] = []
        try:
            cookies = sorted(f"{c.name}={_session_identity(c.value)}" for c in executor.cookies)
            parts.append("cookies:" + "|".join(cookies))
        except Exception:  # noqa: BLE001 - a missing session is simply "no state"
            parts.append("cookies:")
        try:
            entries = executor.workspace.list(".")
            sizes = {str(item.get("name")): item.get("size_bytes") for item in entries}
            touched = sorted(
                f"{name}:{sizes[name]}" for name in _action_file_tokens(action) if name in sizes)
            parts.append("files:" + "|".join(touched))
        except Exception:  # noqa: BLE001
            parts.append("files:")
        return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()

    def _classify_outcome(self, result: ToolResult, action: ToolCall) -> AttemptOutcome:
        if result.status == ToolStatus.policy_denied:
            return AttemptOutcome.policy_denied
        if result.status in (ToolStatus.execution_error, ToolStatus.invalid_arguments):
            return AttemptOutcome.tool_misuse
        if result.status in (ToolStatus.timeout, ToolStatus.resource_exceeded, ToolStatus.session_lost):
            return AttemptOutcome.environment_issue
        if result.status == ToolStatus.ok:
            if "no change" in result.summary.lower() or result.summary.strip() in ("", "(no output)"):
                return AttemptOutcome.no_progress
            return AttemptOutcome.accepted
        return AttemptOutcome.no_progress

    def _record_attempt(self, attempts, action: ToolCall, observation: str, outcome: AttemptOutcome,
                        refs: list[str], action_ref: str, events: EventLog, source: str,
                        chain_meta: dict[str, Any] | None = None) -> None:
        aid = f"A-{len(attempts)+1:03d}"
        att = Attempt(
            attempt_id=aid, hypothesis_id=action.hypothesis_id, goal=action.goal,
            action={
                "tool": action.tool_name,
                "arguments": _redact_sensitive(action.arguments),
                "argv": action.arguments.get("argv", []),
                "tool_call_id": action_ref,
            },
            expected_observation=action.expected_observation,
            observation_summary=observation[:2000], outcome=outcome, artifact_refs=refs,
            evidence_refs=list(refs), outcome_source=source,
            hint_keys=list((chain_meta or {}).get("hint_keys", [])),
            evidence_chars=int((chain_meta or {}).get("evidence_chars", 0)),
            hint_chars=int((chain_meta or {}).get("hint_chars", 0)),
        )
        attempts.append(att)


_AWAITING_MARKERS = ("pending", "processing", "still running", "queued",
                     "任务处理中", "正在处理", "等待")


def _awaiting_change(result: Any) -> bool:
    """True when the observation says the work is still in flight."""
    status = getattr(result, "http_status", None)
    if status in (202, 204):
        return True
    text = (getattr(result, "summary", "") or "").lower()
    return any(marker in text for marker in _AWAITING_MARKERS)
