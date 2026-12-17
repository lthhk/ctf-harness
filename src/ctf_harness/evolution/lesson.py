"""Lesson: one reusable piece of experience, bound to a scene class.

A run produces a trace; a *lesson* is what survives the run. Two gates decide
whether a candidate may become a lesson:

* **too specific** - the statement carries the identity of one task (task id,
  run id, host:port, flag literal, digest, platform token). Such a statement
  is a transcript excerpt, not experience: it cannot help on the next task.
* **too general** - the statement carries no observable cue and no actionable
  next step. "Be careful with SQL injection" teaches nothing at solve time.
  A lesson has to say *what to look for* and *what to do next*.

The scene vocabulary is the project's own skill registry (plus `workflow` for
the cross-cutting "how to work" lessons). Nothing here knows a challenge
family: a scene is a technique class, not a task.

Design references:
* Reflexion (Shinn et al., 2023) - a failed trajectory becomes a natural
  language reflection that is fed back into the next attempt.
* ExpeL (Zhao et al., 2024) / Voyager (Wang et al., 2023) - experience lives in
  a library and is retrieved per scene; a rule is trusted only when more than
  one episode supports it.
* Generative Agents (Park et al., 2023) - many low level observations are
  merged into one higher level statement.
* OpenHands microagents - the reusable artifact is a Markdown file that the
  agent reads at solve time.
* Agentless (Xia et al., 2024) - failure modes are summarised as patterns.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable
from urllib.parse import urlsplit


class LessonType(str, Enum):
    """What kind of experience a lesson carries."""

    technique = "technique"        # 手法：某个场景下有效的做法
    pitfall = "pitfall"            # 坑：某个场景下反复踩中的失败原因
    verification = "verification"  # 验证：怎么确认一件事真的成立
    workflow = "workflow"          # 工作流：怎么用工具、怎么排预算


class ScopeVerdict(str, Enum):
    ok = "ok"
    too_specific = "too_specific"
    too_general = "too_general"


SCENE_WORKFLOW = "workflow"

_KNOWLEDGE_DIR_BY_PREFIX = (
    ("web-", "web"),
    ("crypto-", "crypto"),
    ("pwn-", "pwn"),
    ("rev-", "reverse"),
    ("misc-", "misc"),
)


def knowledge_dir_for(scene: str) -> str:
    """The knowledge corpus a scene's lessons are written into."""
    for prefix, directory in _KNOWLEDGE_DIR_BY_PREFIX:
        if scene.startswith(prefix):
            return directory
    return "misc"


def scene_vocabulary(skill_names: Iterable[str]) -> list[str]:
    """The scenes a lesson may be filed under.

    The list is derived from the skill registry so that the scene vocabulary
    never drifts away from the skills the agent actually loads. `ctf-router`
    is a router, not a scene, and `workflow` covers the lessons that are about
    working rather than about a vulnerability class.
    """
    scenes = {str(name).strip() for name in skill_names if str(name).strip()}
    scenes.discard("ctf-router")
    scenes.add(SCENE_WORKFLOW)
    return sorted(scenes)


# --- specificity -----------------------------------------------------------

# A statement carrying any of these carries the identity of one task.
_SPECIFIC_PATTERNS: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("flag_literal",
     re.compile(r"\b[A-Za-z0-9_]{0,12}\{[A-Za-z0-9_!@#$%^&*+=./-]{8,}\}"),
     "flag 字面量"),
    ("platform_token",
     re.compile(r"\bctfd_[A-Za-z0-9]{4,}\b"),
     "平台令牌"),
    ("long_hex",
     re.compile(r"\b[0-9a-f]{32,}\b", re.IGNORECASE),
     "长十六进制串（摘要/密钥）"),
    ("run_id",
     re.compile(r"\bR-\d{8,14}-[0-9a-f]{4,}\b", re.IGNORECASE),
     "运行 ID"),
    ("task_id",
     re.compile(r"\b(?:XBEN|XBOW|RANGE|NATAS|FLAG)-?\d[\w.-]*\b", re.IGNORECASE),
     "题目标识"),
    ("ipv4",
     re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b"),
     "具体地址"),
    ("url_with_ip",
     re.compile(r"https?://\d{1,3}(?:\.\d{1,3}){3}"),
     "带地址的 URL"),
    ("url_with_domain",
     re.compile(r"https?://(?!(?:example\.(?:com|org|net)|localhost)\b)"
                r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?::\d{1,5})?", re.IGNORECASE),
     "带具体域名的 URL"),
    ("bare_domain",
     re.compile(r"\b(?!(?:example\.(?:com|org|net))\b)"
                r"(?:[A-Za-z0-9-]+\.)+(?:com|net|org|io|cn|co|app|dev|local|"
                r"internal|lan|test|cloud|site|tech|ai)\b", re.IGNORECASE),
     "具体域名"),
    ("host_port",
     re.compile(r"\blocalhost:\d{1,5}\b", re.IGNORECASE),
     "具体地址"),
    ("uuid",
     re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
                re.IGNORECASE),
     "具体对象 ID"),
    ("business_id",
     re.compile(r"(?i)\b(?:user|account|profile|order|post|item|product|object|record|"
                r"file|document|message|ticket|customer|member|job|session)[_-]?id"
                r"\s*[=:]\s*['\"]?[A-Za-z0-9_-]{2,}"),
     "具体业务对象 ID"),
    ("object_path",
     re.compile(r"(?i)/(?:users?|accounts?|profiles?|orders?|posts?|items?|products?|"
                r"objects?|records?|files?|documents?|messages?|tickets?|customers?|"
                r"members?)/(?:\d{2,}|[0-9a-f]{8,}|[A-Za-z0-9_-]{12,})\b"),
     "具体业务对象 ID"),
    ("base64_blob",
     re.compile(r"\b[A-Za-z0-9+/]{24,}={1,2}\b"),
     "base64 串"),
)


# A cue that names nothing observable is a slogan, not a cue.
_CUE_TOKENS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("status_code",
     re.compile(r"\b(?:200|201|204|301|302|304|400|401|403|404|405|500|502|503)\b")),
    ("header",
     re.compile(r"\b(?:Content-Type|Set-Cookie|Location|Server|X-Powered-By|Content-Length|"
                r"WWW-Authenticate|Allow|Authorization|Transfer-Encoding)\b", re.IGNORECASE)),
    ("tool",
     re.compile(r"\b(?:web|sandbox|artifact|knowledge|notes|target|binary|session|ssh|ctfd)"
                r"\.[a-z_]+\b")),
    ("http_verb",
     re.compile(r"\b(?:GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\b")),
    ("file",
     re.compile(r"\b[\w./-]+\.(?:php\d?|py|txt|log|html?|js|json|xml|zip|tar|gz|bak|conf|ini)\b",
                re.IGNORECASE)),
    ("payload",
     re.compile(r"(?:\bUNION\b|\bSELECT\b|\bWHERE\b|\bORDER BY\b|\bGROUP BY\b|' OR\b|\bOR 1=1\b|"
                r"\.\./|%00|\$\{|<\?php|\bSLEEP\s*\(|\bBENCHMARK\s*\(|\bcat\s+/\b|"
                r"\bbase64\b|\bmd5\b|\bsha1\b|\bnslookup\b|\bcurl\b|\bchmod\b|\b/dev/tcp\b)")),
    ("parameter",
     re.compile(r"[?&][A-Za-z_][A-Za-z0-9_]*=")),
    ("verification",
     re.compile(r"\b(?:VERIFIED|REJECTED|FORMAT_VALID|NOT_CHECKED|UNAVAILABLE|ERROR|"
                r"candidate_rejected|token_budget_exhausted|max_steps_reached|"
                r"tool_call_limit_exhausted|wall_time_exhausted|no_progress|stop_code)\b",
                re.IGNORECASE)),
)

# A next step that names no tool, no verb and no payload is advice, not a step.
_ACTION_TOKENS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("tool",
     re.compile(r"\b(?:web|sandbox|artifact|knowledge|notes|target|binary|session|ssh|ctfd)"
                r"\.[a-z_]+\b")),
    ("http_verb",
     re.compile(r"\b(?:GET|POST|PUT|DELETE|PATCH|HEAD|OPTIONS)\b")),
    ("payload",
     re.compile(r"(?:\bUNION\b|\bSELECT\b|\bWHERE\b|\bORDER BY\b|\bGROUP BY\b|' OR\b|\bOR 1=1\b|"
                r"\.\./|%00|\$\{|<\?php|\bSLEEP\s*\(|\bBENCHMARK\s*\(|\bcat\s+/\b|"
                r"\bbase64\b|\bmd5\b|\bsha1\b|\bnslookup\b|\bcurl\b|\bchmod\b|\b/dev/tcp\b)")),
    ("parameter",
     re.compile(r"[?&][A-Za-z_][A-Za-z0-9_]*=")),
    ("file",
     re.compile(r"\b[\w./-]+\.(?:php\d?|py|txt|log|html?|js|json|xml|zip|tar|gz|bak|conf|ini)\b",
                re.IGNORECASE)),
    ("header_name",
     re.compile(r"\b(?:Set-Cookie|Content-Type|X-[A-Za-z-]+)\b", re.IGNORECASE)),
)


_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "when", "then", "than",
    "are", "was", "were", "been", "being", "has", "had", "have", "did", "does",
    "not", "but", "you", "your", "its", "it's", "use", "using", "used", "can",
    "will", "would", "should", "could", "may", "might", "must", "one", "two",
    "the", "a", "an", "of", "to", "in", "on", "at", "by", "or", "if", "is",
    "it", "as", "be", "we", "i", "s", "t", "d", "ll", "m", "re", "ve",
    "的", "了", "是", "在", "和", "与", "或", "把", "被", "对", "从", "到", "就",
    "也", "很", "还", "会", "要", "不", "没", "有", "这", "那", "个", "上", "下",
    "中", "用", "做", "可以", "如果", "因为", "所以", "先", "再", "后", "时",
}

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_WORD_RE = re.compile(r"[a-z0-9_]{2,}")

# Function characters carry no meaning of their own; a bigram that only exists
# because of them is an accident of the wording, not a difference in the
# experience.
_CJK_FUNCTION_CHARS = set(
    "的了是在和与或把被对从到就也很还会要不没有这那个上下中用做"
    "可以如果因为所以先后时来去它们之其所将而且但则却乃亦于以之"
)


def content_terms(text: str) -> set[str]:
    """The content words of a statement, used to compare two lessons.

    Chinese has no spaces, so a run of CJK characters contributes its bigrams.
    """
    terms: set[str] = set()
    for match in _CJK_RE.finditer(text or ""):
        run = match.group()
        for index in range(len(run) - 1):
            pair = run[index:index + 2]
            if pair[0] in _CJK_FUNCTION_CHARS or pair[1] in _CJK_FUNCTION_CHARS:
                continue
            terms.add(pair)
    for token in _WORD_RE.findall((text or "").lower()):
        if token not in _STOPWORDS:
            terms.add(token)
    return terms


def _first_match(patterns: tuple[tuple[str, re.Pattern[str]], ...], text: str) -> str:
    for name, pattern in patterns:
        if pattern.search(text):
            return name
    return ""


_NUMBERED_ASSET = re.compile(
    r"\b([a-z][a-z_-]{2,})([0-9]{1,2})(?=\.[a-z0-9]{1,4}\b|[/、,，])", re.IGNORECASE)

_UI_LABEL_RE = re.compile(
    r"(?:按钮|按钮文本|界面标签|页面标签|页面文案|提示文案|字段标签|控件|判定文本|"
    r"响应文案|返回文案)(?:是|为|[:：])?\s*[「『\"']([^」』\"']{2,60})[」』\"']",
    re.IGNORECASE)
_FIELD_GROUP_RE = re.compile(
    r"(?:字段组合|表单字段|固定字段)(?:是|为|[:：])?\s*[\[\{（(]([^\]\}）)]{2,160})[\]\}）)]",
    re.IGNORECASE)
_GENERIC_UI_LABELS = {
    "login", "log in", "sign in", "logout", "submit", "register", "sign up",
    "search", "upload", "save", "cancel", "ok", "confirm", "username", "password",
    "email", "file", "submit", "登录", "注册", "提交", "搜索", "上传", "保存",
    "取消", "确定", "用户名", "密码", "邮箱", "文件", "首页", "退出",
}
_GENERIC_UI_KEYWORDS = (
    "error", "invalid", "incorrect", "wrong", "denied", "forbidden", "unauthorized",
    "required", "failed", "failure", "success", "not found", "login", "password",
    "username", "credential", "错误", "无效", "失败", "拒绝", "未授权", "不存在",
    "必填", "成功", "登录", "密码", "用户名", "验证码", "权限",
)
_COMMON_FORM_FIELDS = {
    "username", "user", "name", "password", "pass", "passwd", "email", "token",
    "csrf", "csrf_token", "action", "next", "redirect", "url", "uri", "path",
    "query", "search", "q", "id", "file", "filename", "upload", "content", "data",
    "json", "xml", "template", "cmd", "command", "input", "message", "text", "title",
    "comment", "note", "status", "role", "admin", "key", "code", "callback", "return",
    "source", "target", "host", "port", "format", "type", "page", "sort", "filter",
}


def _specific_ui_label(text: str) -> bool:
    """A quoted product-specific label is not a reusable observation."""
    for match in _UI_LABEL_RE.finditer(text or ""):
        label = match.group(1).strip()
        low = label.lower()
        if low in _GENERIC_UI_LABELS:
            continue
        # A label that combines identifiers or underscored/business strings is
        # an implementation detail of one page, even if one word is generic.
        if "/" in label or "_" in label:
            return True
        if any(keyword in low for keyword in _GENERIC_UI_KEYWORDS):
            continue
        if len(label) >= 3:
            return True
    return False


def _specific_field_combination(text: str) -> bool:
    """A fixed list of several product-specific field names is task-specific."""
    for match in _FIELD_GROUP_RE.finditer(text or ""):
        raw = match.group(1)
        names = [item.strip().strip("'\"`").lower()
                 for item in re.split(r"[,，、/|;\s]+", raw) if item.strip()]
        names = [name for name in names if re.match(r"^[a-z_][a-z0-9_.-]*$", name)]
        if len(names) < 3:
            continue
        uncommon = [name for name in names if name not in _COMMON_FORM_FIELDS]
        if len(uncommon) >= 2 and len(uncommon) >= len(names) / 2:
            return True
    return False


def _enumerated_instances(text: str) -> bool:
    """Two or more numbered instances of one asset name.

    `xss1.css`, `xss2.css`, `xss4.css` are files that exist on exactly one
    target: a lesson that quotes them is quoting a path table, not a method.
    A single numbered file is not enough evidence - `utf8.txt` says nothing
    about the target - and long numbers are versions or digests, not instance
    numbers (`sha256`, `cve-2021-42013`).
    """
    numbers: dict[tuple[str, str], set[str]] = {}
    for stem, number in _NUMBERED_ASSET.findall(text or ""):
        numbers.setdefault(stem.lower(), set()).add(number)
    return any(len(found) >= 2 for found in numbers.values())


_SENSITIVE_KEY_RE = re.compile(
    r"(?i)(?:^|[_\-])(?:password|passwd|pwd|secret|token|access[_-]?token|"
    r"authorization|cookie|api[_-]?key|apikey|session(?:[_-]?id)?|credential|"
    r"private[_-]?key|basic[_-]?auth)(?:$|[_\-])"
)
_SENSITIVE_QUERY_KEY_RE = re.compile(
    r"(?i)^(?:token|access_token|api_key|apikey|key|secret|password|passwd|pwd|"
    r"auth|authorization|cookie|session|sessionid|sid|code|id|uid|user|username|"
    r"email|account|profile|file|path)$"
)
_SENSITIVE_HEADER_RE = re.compile(
    r"(?i)^(?:authorization|proxy-authorization|cookie|set-cookie|x-api-key|"
    r"x-auth-token|x-access-token|api-key)$"
)
_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
_AUTH_HEADER_LINE_RE = re.compile(
    r"(?im)^(\s*(?:proxy-)?authorization\s*:\s*)(.+)$")
_COOKIE_HEADER_LINE_RE = re.compile(r"(?im)^(\s*(?:set-)?cookie\s*:\s*)(.+)$")
_AUTH_SCHEME_RE = re.compile(
    r"(?i)\b(Bearer|Basic)\s+([^\s\"'<>]{4,})")
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)(['\"]?(?:password|passwd|pwd|secret|token|access[_-]?token|"
    r"api[_-]?key|authorization|cookie|session[_-]?id)['\"]?\s*[:=]\s*['\"]?)"
    r"([^'\"&\s,;}]+)(['\"]?)")
_QUERY_SECRET_RE = re.compile(
    r"(?i)([?&](?:token|access_token|api_key|apikey|key|secret|password|passwd|pwd|"
    r"auth|authorization|cookie|session|sessionid|sid|code|id|uid|user|username|"
    r"email|account|profile|file|path)=)([^&\s\"'<>]+)")
_IP_PORT_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b")
_LOCALHOST_PORT_RE = re.compile(r"\blocalhost(?::\d{1,5})?\b", re.IGNORECASE)
_DOMAIN_RE = re.compile(
    r"\b(?:[A-Za-z0-9-]+\.)+(?:com|net|org|io|cn|co|app|dev|local|internal|"
    r"lan|test|cloud|site|tech|ai)(?::\d{1,5})?\b", re.IGNORECASE)


def _redact_url(raw: str, *, redact_all_query: bool = False) -> str:
    """Keep the endpoint shape, remove the concrete host and sensitive values."""
    if not raw:
        return raw
    trailing = ""
    while raw and raw[-1] in ".,;)]}":
        trailing = raw[-1] + trailing
        raw = raw[:-1]
    try:
        parts = urlsplit(raw)
    except ValueError:
        return "<URL>" + trailing
    scheme = parts.scheme or "http"
    query: list[str] = []
    if parts.query:
        for pair in parts.query.split("&"):
            if not pair:
                continue
            key, sep, value = pair.partition("=")
            if not sep:
                query.append(key)
                continue
            sensitive = bool(_SENSITIVE_QUERY_KEY_RE.match(key))
            token_like = (
                len(value) >= 16 and re.fullmatch(r"[A-Za-z0-9._~+/=-]+", value or "") is not None
            )
            if redact_all_query or sensitive or token_like:
                query.append(f"{key}=<VALUE>")
            else:
                query.append(f"{key}={value}")
    out = f"{scheme}://<HOST>{parts.path or '/'}"
    if query:
        out += "?" + "&".join(query)
    return out + trailing


def scrub_run_secrets(text: str, secrets: Iterable[str], *,
                      redact_query_values: bool = False) -> str:
    """Blank the values that belong to this run only.

    The statement keeps the shape of the answer ("it is 64 hex characters")
    but not the answer. A value that came from this run is not a sign of a
    task-specific lesson; it is the thing the lesson is about.
    """
    out = text or ""
    for secret in sorted({str(s) for s in secrets if s and len(str(s)) >= 4},
                         key=len, reverse=True):
        out = out.replace(secret, "<VALUE>")
    out = _AUTH_HEADER_LINE_RE.sub(r"\1<VALUE>", out)
    out = _COOKIE_HEADER_LINE_RE.sub(r"\1<VALUE>", out)
    out = _AUTH_SCHEME_RE.sub(r"\1 <VALUE>", out)
    out = _SECRET_ASSIGNMENT_RE.sub(r"\1<VALUE>\3", out)
    out = _URL_RE.sub(
        lambda match: _redact_url(match.group(0), redact_all_query=redact_query_values),
        out,
    )
    if redact_query_values:
        out = re.sub(
            r"([?&][A-Za-z_][A-Za-z0-9_.-]*=)([^&\s\"'<>]+)",
            r"\1<VALUE>",
            out,
        )
    else:
        out = _QUERY_SECRET_RE.sub(r"\1<VALUE>", out)
    out = _IP_PORT_RE.sub("<HOST>", out)
    out = _LOCALHOST_PORT_RE.sub("<HOST>", out)
    out = _DOMAIN_RE.sub("<HOST>", out)
    return out


def _is_sensitive_key(key: str) -> bool:
    text = str(key or "").strip()
    if not text:
        return False
    return bool(_SENSITIVE_KEY_RE.search(text)
                or _SENSITIVE_HEADER_RE.match(text)
                or _SENSITIVE_QUERY_KEY_RE.match(text))


def sanitize_arguments(value: Any, secrets: Iterable[str] = (), *,
                       redact_query_values: bool = True) -> Any:
    """Recursively sanitize request arguments before they enter a reflection prompt."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key)
            if _is_sensitive_key(name):
                out[name] = "<VALUE>"
            elif name.lower() == "headers" and isinstance(item, dict):
                out[name] = sanitize_arguments(item, secrets, redact_query_values=redact_query_values)
            elif name.lower() in ("basic_auth", "auth") and isinstance(item, dict):
                out[name] = {str(k): "<VALUE>" if _is_sensitive_key(str(k)) or
                             str(k).lower() in ("username", "password", "user", "pass")
                             else sanitize_arguments(v, secrets,
                                                     redact_query_values=redact_query_values)
                             for k, v in item.items()}
            else:
                out[name] = sanitize_arguments(item, secrets,
                                               redact_query_values=redact_query_values)
        return out
    if isinstance(value, (list, tuple)):
        return type(value)(sanitize_arguments(item, secrets,
                                              redact_query_values=redact_query_values)
                           for item in value)
    if isinstance(value, str):
        return scrub_run_secrets(value, secrets, redact_query_values=redact_query_values)
    return value


def _collect_reflected_secrets(value: Any, out: set[str]) -> None:
    """Collect concrete values that must not survive into a reflection prompt."""
    if isinstance(value, dict):
        for key, item in value.items():
            name = str(key)
            if _is_sensitive_key(name):
                if isinstance(item, (str, int, float)):
                    text = str(item).strip()
                    if len(text) >= 4:
                        out.add(text)
                        for match in _AUTH_SCHEME_RE.finditer(text):
                            token = match.group(2)
                            if len(token) >= 4:
                                out.add(token)
                        if "," in text:
                            for part in text.split(","):
                                _, _, cookie_value = part.partition("=")
                                cookie_value = cookie_value.strip()
                                if len(cookie_value) >= 4:
                                    out.add(cookie_value)
                else:
                    _collect_reflected_secrets(item, out)
            else:
                _collect_reflected_secrets(item, out)
        return
    if isinstance(value, (list, tuple, set)):
        for item in value:
            _collect_reflected_secrets(item, out)
        return
    if not isinstance(value, str):
        return
    text = value
    for match in _AUTH_SCHEME_RE.finditer(text):
        token = match.group(2)
        if len(token) >= 4:
            out.add(token)
    for match in _QUERY_SECRET_RE.finditer(text):
        token = match.group(2)
        if len(token) >= 4:
            out.add(token)
    for match in _URL_RE.finditer(text):
        try:
            parts = urlsplit(match.group(0))
        except ValueError:
            continue
        for candidate in (parts.netloc, parts.hostname or ""):
            candidate = candidate.strip()
            if len(candidate) >= 4 and candidate.lower() not in ("example.com", "localhost"):
                out.add(candidate)
    for regex in (_IP_PORT_RE, _DOMAIN_RE, _LOCALHOST_PORT_RE):
        for match in regex.finditer(text):
            candidate = match.group(0).strip()
            if len(candidate) >= 4:
                out.add(candidate)


def collect_reflected_secrets(value: Any) -> list[str]:
    """The concrete host/credential values present in run arguments."""
    out: set[str] = set()
    _collect_reflected_secrets(value, out)
    return sorted(out, key=len, reverse=True)


@dataclass
class Lesson:
    """One reusable experience: a cue, the lesson, and the next step."""

    scene: str
    lesson_type: LessonType
    cue: str
    lesson: str
    next_step: str
    origin: str = "success"          # success | failure
    confidence: float = 0.5
    evidence: list[str] = field(default_factory=list)   # artifact refs
    runs: list[str] = field(default_factory=list)       # source run ids
    tasks: list[str] = field(default_factory=list)      # source task ids
    challenges: list[str] = field(default_factory=list) # independent challenge ids
    status: str = "active"                              # active | superseded | retired
    lesson_version: int = 1
    lesson_id: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.lesson_type, LessonType):
            self.lesson_type = LessonType(str(self.lesson_type))
        self.scene = str(self.scene or "").strip()
        self.cue = str(self.cue or "").strip()
        self.lesson = str(self.lesson or "").strip()
        self.next_step = str(self.next_step or "").strip()
        self.origin = str(self.origin or "success")
        self.status = str(self.status or "active").strip().lower()
        try:
            self.lesson_version = max(1, int(self.lesson_version or 1))
        except (TypeError, ValueError):
            self.lesson_version = 1
        self.challenges = sorted({str(item).strip() for item in (self.challenges or [])
                                  if str(item).strip()})
        self.runs = sorted({str(item).strip() for item in (self.runs or []) if str(item).strip()})
        self.tasks = sorted({str(item).strip() for item in (self.tasks or []) if str(item).strip()})
        self.evidence = sorted({str(item).strip() for item in (self.evidence or [])
                                if str(item).strip()})
        try:
            self.confidence = max(0.0, min(1.0, float(self.confidence)))
        except (TypeError, ValueError):
            self.confidence = 0.5
        if not self.lesson_id:
            self.lesson_id = lesson_id_for(self)

    # --- identity ---
    def terms(self) -> set[str]:
        return content_terms(f"{self.cue} {self.lesson} {self.next_step}")

    def similarity(self, other: "Lesson") -> float:
        """Jaccard overlap of the two statements' content words."""
        mine, theirs = self.terms(), other.terms()
        if not mine or not theirs:
            return 0.0
        return len(mine & theirs) / len(mine | theirs)

    # --- scope ---
    def scope(self) -> tuple[ScopeVerdict, str]:
        """Is this statement reusable, and if not, why not."""
        body = f"{self.cue}\n{self.lesson}\n{self.next_step}"
        for name, pattern, label in _SPECIFIC_PATTERNS:
            if pattern.search(body):
                return ScopeVerdict.too_specific, f"{label}：{name}"
        if _enumerated_instances(body):
            return ScopeVerdict.too_specific, "带序号的实例文件名：某个目标私有的路径表"
        if _specific_ui_label(body):
            return ScopeVerdict.too_specific, "具体界面标签：只属于某一个页面"
        if _specific_field_combination(body):
            return ScopeVerdict.too_specific, "具体字段组合：只属于某一个表单"
        if len(self.cue) < 8:
            return ScopeVerdict.too_general, "线索太短，无法判断何时适用"
        if not _first_match(_CUE_TOKENS, self.cue):
            return ScopeVerdict.too_general, "线索里没有可观察的信号"
        if len(self.next_step) < 6:
            return ScopeVerdict.too_general, "下一步太短，无法执行"
        if not _first_match(_ACTION_TOKENS, self.next_step):
            return ScopeVerdict.too_general, "下一步没有可执行的动作"
        if len(self.lesson) < 8:
            return ScopeVerdict.too_general, "经验陈述太短"
        return ScopeVerdict.ok, ""

    def is_reusable(self) -> bool:
        return self.scope()[0] is ScopeVerdict.ok

    # --- serialisation ---
    def to_dict(self) -> dict[str, Any]:
        return {
            "lesson_id": self.lesson_id,
            "scene": self.scene,
            "type": self.lesson_type.value,
            "cue": self.cue,
            "lesson": self.lesson,
            "next_step": self.next_step,
            "origin": self.origin,
            "confidence": self.confidence,
            "evidence": list(self.evidence),
            "runs": list(self.runs),
            "tasks": list(self.tasks),
            "challenges": list(self.challenges),
            "status": self.status,
            "lesson_version": self.lesson_version,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Lesson":
        return cls(
            scene=str(data.get("scene") or ""),
            lesson_type=LessonType(str(data.get("type") or data.get("lesson_type") or "technique")),
            cue=str(data.get("cue") or ""),
            lesson=str(data.get("lesson") or ""),
            next_step=str(data.get("next_step") or ""),
            origin=str(data.get("origin") or "success"),
            confidence=data.get("confidence", 0.5),
            evidence=list(data.get("evidence") or []),
            runs=list(data.get("runs") or []),
            tasks=list(data.get("tasks") or []),
            challenges=list(data.get("challenges") or []),
            status=str(data.get("status") or "active"),
            lesson_version=data.get("lesson_version", 1),
            lesson_id=str(data.get("lesson_id") or ""),
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


def lesson_id_for(lesson: Lesson) -> str:
    """A stable id: the same statement from two runs gets the same id."""
    digest = hashlib.sha256(
        "|".join([lesson.scene, lesson.lesson_type.value, lesson.cue,
                  lesson.lesson, lesson.next_step]).encode("utf-8")
    ).hexdigest()
    return f"L-{digest[:12]}"


def normalize_key(scene: str, lesson_type: str, text: str) -> str:
    """The key two lessons must share to count as the same experience."""
    terms = sorted(content_terms(text))
    digest = hashlib.sha256(
        "|".join([scene, lesson_type, " ".join(terms)]).encode("utf-8")
    ).hexdigest()
    return f"{scene}/{lesson_type}/{digest[:16]}"

