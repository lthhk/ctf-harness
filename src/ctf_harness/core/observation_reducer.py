"""Reduce raw tool output into high-signal observations for small models."""
from __future__ import annotations

import html
import re
import urllib.parse
from typing import Any

from .web_recon import extract_credentials, parse_html


_ERROR_PATTERNS = (
    r"(?i)incorrect username or password",
    r"(?i)invalid (?:username|password|credentials|token)",
    r"(?i)login failed",
    r"(?i)unauthorized|forbidden",
    r"(?i)not found",
    # A framework that rejects the request itself: the fix belongs to the
    # request (its Host, its headers), not to the endpoint.
    r"(?i)invalid http_host header|invalid host header|disallowedhost",
    r"(?i)internal server error",
    r"(?i)validation error",
    r"(?i)syntaxerror|traceback",
    r"登录失败|密码错误|用户名或密码",
    # A form that answers with a complaint about the submitted value.
    r"(?i)already exists|already taken|already registered|is invalid|not allowed|must be|no such user",
    r"已存在|已被注册|不合法|不允许|格式不正确",
)


#: Every hint declares how decisive it is and which action it can help. An
#: observation may carry at most MAX_HINTS of them, highest priority first, and
#: only the ones that bear on the action the model is about to take. The rest of
#: the budget belongs to the evidence: a model that is told the conclusion but
#: cannot see the response cannot check it.
MAX_HINTS = 2
EVIDENCE_FLOOR = 0.6

HINT_SPECS: dict[str, tuple[int, frozenset[str]]] = {
    # Tier 1 - the response contradicts what the model is about to assume.
    "forbidden_hint": (100, frozenset({"*"})),
    "http_auth_hint": (99, frozenset({"*"})),
    "login_required_hint": (99, frozenset({"*"})),
    "time_blind_sqli_hint": (98, frozenset({"*"})),
    "session_hint": (97, frozenset({"*"})),
    "empty_page_hint": (96, frozenset({"*"})),
    "blind_sqli_hint": (95, frozenset({"*"})),
    "ssrf_hint": (94, frozenset({"*"})),
    # Tier 2 - the technique the page reveals.
    "sql_quote_hint": (88, frozenset({"web.request:POST", "web.request:GET"})),
    "command_hint": (87, frozenset({"*"})),
    "strict_filter_hint": (86, frozenset({"*"})),
    "separator_hint": (85, frozenset({"*"})),
    "upload_hint": (85, frozenset({"web.upload"})),
    "include_hint": (84, frozenset({"*"})),
    "php_include_hint": (84, frozenset({"*"})),
    "include_page_hint": (84, frozenset({"*"})),
    "xor_hint": (83, frozenset({"*"})),
    "encoding_hint": (82, frozenset({"*"})),
    "sql_hint": (81, frozenset({"web.request:POST", "web.request:GET"})),
    "cookie_hint": (80, frozenset({"*"})),
    "referer_hint": (79, frozenset({"*"})),
    "knowledge_hint": (78, frozenset({"*"})),
    "authz_hint": (77, frozenset({"*"})),
    "auth_hint": (76, frozenset({"*"})),
    # Tier 3 - how to shape the next request.
    "post_method_hint": (72, frozenset({"web.request:POST"})),
    "sqli_form_hint": (71, frozenset({"web.request:POST", "web.request:GET"})),
    "assignment_hint": (70, frozenset({"web.request:POST", "web.request:GET"})),
    "form_hint": (69, frozenset({"web.request:POST"})),
    "apache_hint": (64, frozenset({"*"})),
    "flask_hint": (64, frozenset({"*"})),
    "behavior_hint": (63, frozenset({"*"})),
    "inline_hint": (62, frozenset({"*"})),
    "graphql_hint": (61, frozenset({"*"})),
    "filter_hint": (60, frozenset({"*"})),
}


def _hint_key(line: str) -> str:
    head = line.split(":", 1)[0]
    return head if head in HINT_SPECS else ""


def _assemble_evidence_first(lines: list[str], max_chars: int, action_sig: str,
                             meta: dict[str, Any] | None) -> str:
    """Header, then evidence, then the hints that survive the budget.

    The old order put every hint in front of the response and cut the tail, so
    the lines that decide the level (`mysqli_query`, a commented-out `echo`)
    were the ones removed. Evidence now has a floor and hints are what gets
    truncated.
    """
    header: list[str] = []
    evidence: list[str] = []
    hints: list[tuple[int, str, str]] = []
    filtered: list[str] = []
    for line in lines:
        key = _hint_key(line)
        if not key:
            (header if not evidence and not hints and line.startswith(
                ("HTTP ", "final_url:", "title:", "content_type:", "set_cookie:", "app_source:"))
             else evidence).append(line)
            continue
        priority, relevant_to = HINT_SPECS[key]
        # An unknown action cannot be filtered on: keeping the hint is the only
        # honest choice, the cap below still bounds how many survive.
        if action_sig not in ("", "*") and "*" not in relevant_to \
                and action_sig not in relevant_to:
            filtered.append(key)
            continue
        hints.append((priority, key, line))

    hints.sort(key=lambda item: (-item[0], item[1]))
    kept = hints[:MAX_HINTS]
    dropped = [key for _p, key, _l in hints[MAX_HINTS:]]

    header_text = "\n".join(header)
    hint_lines = [line for _p, _k, line in kept]
    if dropped:
        # A hint that did not fit is still a fact about the page: naming it
        # costs a few characters and lets the model ask for it by key.
        hint_lines.append("more_hints: " + ", ".join(dropped))
    hint_text = "\n".join(hint_lines)
    evidence_text = "\n".join(evidence)

    floor = int(max_chars * EVIDENCE_FLOOR)
    ev_budget = max(max_chars - len(header_text) - len(hint_text) - 40, floor)
    hint_budget = max_chars - len(header_text) - ev_budget - 20
    if hint_budget < len(hint_text):
        hint_text = hint_text[:max(0, hint_budget)]
    evidence_text = evidence_text[:max(0, ev_budget)]

    parts = [part for part in (header_text, evidence_text, hint_text) if part]
    out = "\n".join(parts)
    if meta is not None:
        meta.update({
            "hint_keys": [key for _p, key, _l in kept],
            "hint_keys_dropped": dropped,
            "hint_keys_filtered": filtered,
            "evidence_chars": len(evidence_text),
            "hint_chars": len(hint_text),
            "header_chars": len(header_text),
            "action_sig": action_sig,
        })
    return out


def reduce_web_observation(
    url: str,
    status: int,
    headers: dict[str, str],
    body: bytes,
    final_url: str | None = None,
    max_chars: int = 1400,
    action_sig: str = "*",
    meta: dict[str, Any] | None = None,
) -> str:
    recon = parse_html(url, status, final_url or url, headers, body)
    lines = [f"HTTP {status} {url}"]
    if final_url and final_url != url:
        lines.append(f"final_url: {final_url}")
    if recon.title:
        lines.append(f"title: {recon.title}")
    content_type = headers.get("Content-Type") or headers.get("content-type") or ""
    if content_type:
        lines.append(f"content_type: {content_type}")
    cookies = [str(value) for key, value in headers.items()
               if str(key).lower() == "set-cookie"]
    if cookies:
        # A cookie the target just set is often the payload of the level
        # (an encrypted value, a session id); the body does not repeat it.
        lines.append("set_cookie: " + " | ".join(cookies[:4]))
    app_frames = _werkzeug_app_frames(body)
    if app_frames:
        # The application's own frames are the only part of a Werkzeug
        # traceback that says what the program does.
        lines.append("app_source: 下面是 traceback 里属于应用自己的栈帧源码：")
        lines.extend(app_frames)
    url_fields: list[str] = []
    form_fields: list[str] = []
    for form in recon.forms[:4]:
        fields = ", ".join(
            f"name={item.name} type={item.type}" for item in form.inputs if item.name
        )
        target = form.action or url
        lines.append(f"form: {form.method} {target} fields=[{fields}]")
        if form.method.upper() == "POST":
            lines.append(
                f"form_target: {target} —— **提交/上传要发给这个地址**"
                "（不是自己编的同名文件、也不是页面上出现过的其它路径）")
        form_fields.extend(
            f"name={item.name} type={item.type}" for item in form.inputs if item.name
        )
        for item in form.inputs:
            if not item.name:
                continue
            lowered = item.name.lower()
            if item.type == "url" or any(token in lowered for token in
                                        ("url", "uri", "link", "webhook", "callback",
                                         "avatar", "picture_url", "image_src")):
                url_fields.append(item.name)
    documented = _endpoints_from_comment("\n".join(recon.comments[:3]))
    if documented:
        lines.append("endpoints: " + " | ".join(documented))
    chain = _documented_ssrf_chain(documented)
    if chain:
        # The page documents both halves of the SSRF chain: a parameter that
        # is a URL the server fetches, and an endpoint it only serves to
        # itself.  Naming them together is what makes the chain usable.
        lines.append(chain)
    if url_fields:
        # A URL field makes the server fetch that address.  It is the way into
        # everything the server can reach and you cannot.
        if chain:
            # The page already says which address belongs in the field.
            # Guessing a path here (a /flag file that does not exist) burns
            # turns and hides the documented endpoint.
            lines.append(
                f"url_field: 表单里有 URL 字段 [{', '.join(url_fields[:4])}]（服务端会自己去取这个地址）。"
                "这个字段就是为上面 ssrf_hint 说的那个受限端点准备的：把该端点的完整地址"
                "（连同查询参数）填进这个字段，不要去猜别的路径。"
            )
        else:
            lines.append(
                f"url_field: 表单里有 URL 字段 [{', '.join(url_fields[:4])}]——服务端会自己去取这个地址，"
                "这是 SSRF 入口：受限的地址（只能 localhost 访问、只能内网访问）"
                "可以靠它拿到，填一个完整 URL（含查询参数）试试。"
                "注意这个 URL 是**服务端**发起的：http://localhost/ 指的是服务端自己那台机器"
                "（不是你正在访问的这台），填你自己这台机器的地址多半取不到东西。"
                "注意服务端机器上的内部端口（80/5000/8080）常和你访问的对外端口不是同一个。"
            )
    if form_fields:
        # "fields=[name:text]" reads as a label and a value, and a small model
        # then sends the type as the parameter name.  Say what the field name
        # is and where it has to go.
        lines.append(
            "form_hint: 请求参数名就是上面 fields 里的 name= 值；"
            "表单字段用 web.request 的 params 传（值会自动 percent-encode："
            "GET 进 query string，POST 同时进请求体，值里的 ? 和 & 不会把表单拆坏）；"
            "data 只在需要原始 body（JSON 等）时用。"
        )
    # The values a select offers are the cheapest first probe: one of them
    # may behave differently from the others.
    seen_options: set[str] = set()
    for name, values in list(recon.selects)[:8]:
        if name in seen_options:
            continue
        seen_options.add(name)
        offered = ", ".join(v for v in values if v)
        if offered:
            lines.append(f"options: {name}=[{offered}]")
    if recon.links:
        lines.append("links: " + ", ".join(recon.links[:12]))
    if final_url and final_url != url and _is_login_page(recon):
        # A request that needs a session is answered with the login page and
        # a 200.  Without this the model reads it as "the request worked" and
        # keeps going with no session at all.
        lines.append(
            f"login_required_hint: 你的请求被带到了 {final_url}（登录页），"
            "说明你还没有会话——这次请求没有生效，返回的 200 是登录页的 200，不是你要的页面。"
            "多半是注册或登录那一步失败了（看上面有没有 post_rejected / 登录失败），"
            "先把账号建出来并登录进去，再回到这个页面重发。"
        )
    for script in recon.inline_scripts[:2]:
        # The page's own script: where it posts and what it asks for.
        flat = re.sub(r"\s+", " ", script)
        lines.append("inline_script: " + flat[:700])
        if "${" in flat:
            lines.append(
                "inline_hint: 上面的脚本里用了 ${...} 插值：输入被拼进查询/语句里，"
                "这就是注入点（GraphQL/SQL/命令都是），可以在这里闭合原语句再追加自己的条件。"
                "注意载荷要放进脚本真正发出去的那个请求里"
                "（比如脚本 POST 的 JSON body 的 query 字段，把模板里的 ${...} 换成载荷），"
                "只把它放在网页表单的 GET 参数上没有用。"
            )
        target = re.search(r"fetch\(\s*['\"]([^'\"]+)['\"]", flat)
        if target:
            lines.append(
                f"inline_hint: 页面上的数据是脚本 POST 到 {target.group(1)} 取的"
                "（body 是 JSON）：网页表单的 GET 参数服务端根本不读。"
                f"要拿数据或做注入，就自己发同样的 POST：用 web.request 的 json 参数写 body，"
                "把脚本模板里的 ${...} 换成你要的值。"
            )
    if url_fields and documented:
        restricted = [item for item in documented if "仅限" in item]
        if restricted:
            # The page carries both halves of the chain: a field the server
            # fetches, and an endpoint it only serves to itself.  Naming them
            # together is what makes the chain usable.
            lines.append(
                f"ssrf_hint: 这个表单有 URL 字段 [{', '.join(url_fields[:4])}]（服务端自己去取这个地址），"
                f"而页面文档里写着「仅限 localhost」的端点有 [{'; '.join(restricted)}]。"
                "把那个端点连同它的参数填进这个字段，就是让服务端替你访问受限地址："
                "值形如 http://localhost<端点路径>?<参数>=值。"
            )
    if recon.images:
        # An image the server fetched and stored is a way back to what it saw.
        lines.append("images: " + ", ".join(recon.images[:10]))
    if recon.assets:
        # An asset URL with a parameter in it names an endpoint; a plain file
        # is usually just the page's own styling and not worth a request.
        page_host = urllib.parse.urlsplit(url).netloc.lower()
        endpoints = []
        for item in recon.assets:
            if "?" not in item and "%3f" not in item.lower():
                continue
            host = urllib.parse.urlsplit(item).netloc.lower()
            # A CDN URL with a query string is not an endpoint of this app.
            if host and host != page_host:
                continue
            endpoints.append(item)
        page_host = urllib.parse.urlsplit(url).netloc.lower()
        plain = [item for item in recon.assets
                 if item not in endpoints
                 and urllib.parse.urlsplit(item).netloc.lower() in ("", page_host)]
        if endpoints:
            lines.append(
                "asset_endpoint: " + ", ".join(endpoints[:8])
                + "——带参数的静态资源 URL 说明应用有个按参数取文件的端点，换参数取值试试。"
            )
        if plain:
            lines.append(
                "assets: " + ", ".join(plain[:8])
                + "（页面自己的静态文件，一般不是入口；除非它指向别的东西）"
            )
    # A comment is often the endpoint documentation of the application, and
    # it is worth more than the visible text of a page that documents itself.
    # The budget is spent on it first, so the visible text is what gets cut
    # when the two do not both fit - and never the comment in the middle.
    comment_text = ""
    if recon.comments:
        for comment in recon.comments[:2]:
            text = re.sub(r"\s+", " ", comment).strip()
            if text:
                comment_text = (comment_text + " " + text).strip()
    if recon.credentials:
        lines.append(
            "visible_credentials: "
            + ", ".join(f"{u}/<hidden>" for u, _ in recon.credentials)
        )
    errors = detect_errors(recon.visible_text)
    if errors:
        lines.append("error_hints: " + " | ".join(errors[:4]))
    # A framework debug page states the exception type and value.  They say
    # what the endpoint wanted - a missing argument, a wrong type - which the
    # traceback tail does not.
    exception = _framework_exception(recon.visible_text)
    if exception:
        lines.append("framework_exception: " + exception)
    forbidden = _forbidden_hint(status)
    if forbidden:
        lines.append(forbidden)
    basic = _basic_auth_hint(status, headers)
    if basic:
        lines.append(basic)
    apache = _apache_hint(headers)
    if apache:
        lines.append(apache)
    flask = _flask_hint(headers, getattr(recon, "visible_text", "") or "")
    if flask:
        lines.append(flask)
    knowledge = _knowledge_hint(recon, status, url_fields)
    if knowledge:
        lines.append(knowledge)
    if status not in (401, 403):
        wrapped_auth = _http_auth_hint(recon.text)
        if wrapped_auth:
            lines.append(wrapped_auth)
    gql_note = _graphql_error_hint(recon.visible_text)
    if gql_note:
        lines.append(gql_note)
    sql_note = _sql_error_hint(recon.visible_text)
    if sql_note:
        lines.append(sql_note)
    admin_note = _admin_branch_hint(recon.visible_text)
    if admin_note:
        lines.append(admin_note)
    blocked = _blocked_keyword(recon.visible_text)
    behaviour = _expected_behaviour(recon.visible_text)
    if blocked and not behaviour:
        # Name the bypass forms with the blocked keyword in them: a small model
        # rarely opens the skill, and "try another way" is not an action.
        key = blocked
        # The forms below split the keyword in two.  A one-character keyword
        # has no second half, and indexing past the end of it used to raise
        # IndexError here - which killed the whole run on a page that merely
        # mentioned a single blocked character.
        head, tail = key[:1], key[1:]
        if tail:
            splits = [
                f"① 拆开拼接 <script>window['{head}'+'{tail}'](...)</script>",
                f"② unicode 转义 {head}\\u{ord(tail[0]):04x}rt 形式",
                f"③ HTML 实体 &#{ord(head[0])};{tail} 形式",
            ]
        else:
            splits = [
                f"① unicode 转义 \\u{ord(head[0]):04x} 形式",
                f"② HTML 实体 &#{ord(head[0])}; 形式",
                f"③ 换标签/事件 <img src=x onerror=...>",
            ]
        lines.append(
            f"filter_hint: 服务端明确拒绝了这个关键字：'{key}'——这就是要绕过的对象。"
            f"按顺序试这几种通用绕过（一次只试一种）："
            + "；".join(splits) + "；"
            "页面还要求的其它内容原样保留在被调用的参数里。"
        )
    if behaviour and not blocked:
        lines.append(behaviour)
    answer_line = _answer_line_hint(recon.text)
    if answer_line:
        # The target just handed the deliverable over: say so first, so the
        # model does not walk past it in the page boilerplate.
        lines.insert(1, answer_line)
    flags = re.findall(r"FLAG\{[^}]+\}", recon.text, flags=re.I)
    if flags:
        unique = list(dict.fromkeys(flags))
        lines.append(
            "flag_candidates: " + ", ".join(unique)
            + "——目标自己把这个字符串吐出来了，这就是交付物。"
            "立刻用 candidate.submit 提交（参数 candidate=" + repr(unique[0]) + "），"
            "提交后用 finish 交付；不要再做别的动作。"
        )
    text = _display_text(recon, body, content_type)
    include = _include_hint(text)
    if include and not any(line.startswith("include_hint:") for line in lines):
        lines.append(include)
    assignment = _assignment_hint(text)
    if assignment and not any(line.startswith("assignment_hint:") for line in lines):
        lines.append(assignment)
    include_path = _php_include_hint(text)
    if include_path and not any(line.startswith("php_include_hint:") for line in lines):
        lines.append(include_path)
    command = _command_hint(text, getattr(recon, "visible_text", "") or "")
    if command and not any(line.startswith("command_hint:") for line in lines):
        lines.append(command)
    xor_note = _xor_hint(text, cookies)
    if xor_note:
        lines.append(xor_note)
    session = _session_hint(text)
    if session and not any(line.startswith("session_hint:") for line in lines):
        lines.append(session)
    timed = "" if session else _time_blind_sqli_hint(text)
    if timed:
        # One oracle per level: telling the model to look for "This user exists"
        # on a page that never prints it is what makes it loop.
        if not any(line.startswith("time_blind_sqli_hint:") for line in lines):
            lines.append(timed)
    elif not session:
        # A session level keeps identity in $_SESSION; sending the model to the
        # blind-injection playbook is what makes it write the wrong script.
        blind = _blind_sqli_hint(text)
        if blind and not any(line.startswith("blind_sqli_hint:") for line in lines):
            lines.append(blind)
    strict = _strict_filter_hint(text)
    if strict and not any(line.startswith("strict_filter_hint:") for line in lines):
        lines.append(strict)
    blocked_sep = _separator_blocked_hint(text)
    # The command hint already says what to do when the input is quoted; two
    # hints about the same thing only crowd the observation.
    if (blocked_sep and not any(line.startswith("separator_hint:") for line in lines)
            and not any(line.startswith("command_hint:") for line in lines)):
        lines.append(blocked_sep)
    empty = _empty_page_hint(recon, url)
    if empty and not any(line.startswith("empty_page_hint:") for line in lines):
        lines.append(empty)
    source_view = _source_view_hint(recon, text)
    if source_view and not any(line.startswith("source_view_hint:") for line in lines):
        lines.append(source_view)
    referer = _referer_hint(text)
    if referer and not any(line.startswith("referer_hint:") for line in lines):
        lines.append(referer)
    upload = _upload_hint(text)
    if upload and not any(line.startswith("upload_hint:") for line in lines):
        lines.append(upload)
    sqli_form = _sqli_form_hint(recon)
    if sqli_form and not any(line.startswith("sqli_form_hint:") for line in lines):
        lines.append(sqli_form)
    include_page = _include_page_hint(recon)
    if include_page and not any(line.startswith("include_page_hint:") for line in lines):
        lines.append(include_page)
    cookie = _cookie_hint(recon, text, status)
    if cookie and not any(line.startswith("cookie_hint:") for line in lines):
        lines.append(cookie)
    post_method = _post_method_hint(text)
    if post_method and not any(line.startswith("post_method_hint:") for line in lines):
        lines.append(post_method)
    sql_quote = _sql_quote_hint(text)
    if sql_quote and not any(line.startswith("sql_quote_hint:") for line in lines):
        lines.append(sql_quote)
    encoding = _encoding_hint(text)
    if encoding and not any(line.startswith("encoding_hint:") for line in lines):
        lines.append(encoding)
    if comment_text:
        lines.append("comment: " + comment_text[:700])
    if text:
        lines.append("visible_text: " + text)
    return _assemble_evidence_first(lines, max_chars, action_sig, meta)


# Parts of an observation that change on every single request. A Django error
# page renders "Server time: ..." on every response, so the raw bytes of two
# identical requests are never equal - and a stall detector that compares raw
# bytes can never see that the model is going in circles.
_VOLATILE_PATTERNS = (
    # RFC 1123: "Tue, 01 Dec 2026 14:07:55 +0000"
    re.compile(r"(?i)\b(?:mon|tue|wed|thu|fri|sat|sun),\s*\d{1,2}\s+[a-z]{3}\s+\d{4}"
               r"\s+\d{2}:\d{2}:\d{2}(?:\s*[+-]\d{4})?"),
    # ISO 8601: "2026-12-01T14:07:55.123456+08:00"
    re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"),
    # A labelled clock: "Server time: ...", "Generated at: ..."
    re.compile(r"(?i)\b(?:server|generated|rendered|completed)[ _-]?time\b\s*[:=]?\s*[^\s<\"']{0,40}"),
    # Per-response tokens that carry no information for the task.
    re.compile(r"(?i)(csrfmiddlewaretoken[\"']?\s*[:=]\s*[\"']?)[A-Za-z0-9]{16,}"),
)


def normalize_observation_text(text: str) -> str:
    """Drop the parts of a response that change on every request."""
    for pattern in _VOLATILE_PATTERNS:
        text = pattern.sub(" ", text)
    return text


def observation_fingerprint(tool_name: str, summary: str, raw_body: bytes | None) -> str:
    """A digest of what an observation says, ignoring its volatile parts.

    The progress tracker compares observations to decide whether the model is
    still moving.  Hashing the raw artifact cannot answer that: a framework
    error page repeats itself with a new timestamp in it, so every retry looks
    like fresh information and the stall rule never fires.

    This fingerprint keeps the information content of the observation - the
    visible text, the page structure, the status - and drops the clocks.
    """
    import hashlib

    if not raw_body:
        return ""
    text = raw_body.decode("utf-8", errors="replace")
    if "<" in text[:4000] and ">" in text[:4000]:
        status = 0
        match = re.match(r"HTTP (\d+)", summary.splitlines()[0] if summary else "")
        if match:
            status = int(match.group(1))
        recon = parse_html("", status, "", {}, raw_body)
        visible = normalize_observation_text(recon.visible_text)
        structure = "|".join([
            str(recon.status),
            recon.title,
            visible,
            str(recon.visible_length),
            ",".join(f"{form.method} {form.action}" for form in recon.forms[:6]),
            ",".join(recon.links[:20]),
            ",".join(recon.images[:20]),
            ",".join(recon.assets[:20]),
            ",".join(recon.comments[:10]),
            ",".join(f"{name}={values}" for name, values in recon.selects[:8]),
            ",".join(str(user) for user, _ in recon.credentials[:5]),
        ])
        return hashlib.sha256(structure.encode("utf-8")).hexdigest()
    # Not HTML: the body itself is the observation.
    return hashlib.sha256(normalize_observation_text(text).encode("utf-8")).hexdigest()


_FRAMEWORK_EXCEPTION = re.compile(
    r"Exception Type:?\s*(?P<type>\w+)\s*Exception Value:?\s*(?P<value>.{0,200}?)"
    r"\s*Exception Location:?",
    re.S,
)


def _framework_exception(text: str) -> str:
    """The exception a framework debug page reports, in one line."""
    match = _FRAMEWORK_EXCEPTION.search(text)
    if not match:
        return ""
    value = re.sub(r"\s+", " ", match.group("value")).strip()
    return f"{match.group('type')}: {value}"[:240]


# The server often says exactly what it refuses.  That sentence is the
# shortest route to a payload that works, so it has to be readable on its own
# instead of buried in the page text.
_FILTER_PATTERNS = (
    re.compile(r"(?i)you\s+(?:can'?t|cannot|can\s+not)\s+use[:\s]+['\"‘“]?([^'\"’”\n]{1,40})"),
    re.compile(r"(?i)['\"]([^'\"]{1,40})['\"]\s+is\s+not\s+allowed"),
    re.compile(r"(?i)(?:keyword|word|term|token|character)s?\s+['\"]?([^'\"\n]{1,40})['\"]?\s+"
               r"(?:is|are)\s+(?:blocked|forbidden|banned|not\s+allowed|invalid)"),
    re.compile(r"(?i)(?:blocked|banned|forbidden|not\s+allowed)\s*[:=]\s*['\"]?([^'\"\n]{1,40})"),
)


_ENDPOINT_HEAD = re.compile(r"(?m)^\s*(?:\d+[.)]|[-*])\s*`?(/[A-Za-z0-9_./-]*)`?(?:\s|$)")
_METHOD_LINE = re.compile(r"(?i)(?:^|\s)method\s*:\s*([A-Za-z]+(?:\s*,\s*[A-Za-z]+)*)")
_PARAM_LINE = re.compile(r"(?m)^\s*[-*]\s*`([A-Za-z0-9_]+)`\s*:")
_RESTRICTED = re.compile(r"(?i)(only accessible from|only reachable from|only from|restricted to)\s+([a-z0-9_.:-]+)")


def _is_login_page(recon: Any) -> bool:
    """A page that asks for a password and offers no way out of the session."""
    has_password = any(
        any(item.type == "password" for item in form.inputs)
        for form in recon.forms[:3]
    )
    if not has_password:
        return False
    if any("logout" in (link or "").lower() for link in recon.links[:20]):
        return False
    text = (recon.visible_text or "").lower()
    return any(word in text for word in ("log in", "login", "sign in", "登录"))


_INCLUDE_RE = re.compile(r"(?i)\b(?:include|include_once|require|require_once)\s*\(?\s*['\"]([^'\"]{2,120})['\"]")


_ASSIGN_RE = re.compile(r"\$[A-Za-z_][A-Za-z0-9_]*\s*=\s*['\"]([^'\"]{6,128})['\"]")


_COMMAND_RE = re.compile(r"(?i)\b(passthru|system|shell_exec|exec|popen|proc_open)\s*\(")
# A shell word only counts when an option or a path follows it.  Plain
# English prose ("you can find the password") is not a command, and an
# injection hint that fires on it sends the model down the wrong road.
_GREP_RE = re.compile(r"(?i)\b(grep|sed|awk|cat|find|ls)\s+(?:-[a-zA-Z]|/|~|\$|\")")


def _xor_hint(text: str, cookies: list[str]) -> str:
    """The cookie is XOR encrypted; a known plaintext in the source gives the key.

    Repeating-key XOR and recovering the key from a known plaintext are
    general cryptanalysis, so nothing here names a level or a family: the
    script for it lives in the knowledge base.
    """
    if not re.search(r"(?i)xor", text or ""):
        return ""
    if not cookies:
        return ""
    return (
        "xor_hint: cookie 用 XOR 加密，密钥在源码/view-source 里被替换成了占位符——"
        "但**明文是已知的**：源码里默认那份值就是**已知明文**。"
        "密文在 **Set-Cookie 头**里，"
        "已知明文与密文逐字节 XOR 就得到密钥；"
        "⚠️ 如果已知明文比密钥短，差的那几位要用到密钥的后几位，"
        "要**找出密钥的周期**再外推；"
        "最后把新明文加密回去 → base64 → 作为 Cookie 头送回去"
        "（**算出来的串是请求头，不是答案**），页面回给你的那串交付值才是答案。"
        "脚本用 knowledge.lookup 查询「xor 密钥 周期」拿。"
    )


_ECHO_EXISTS_LINE_RE = re.compile(r"(?i)echo[^\n]{0,160}?exists")
_COMMENTED_ECHO_RE = re.compile(r"(?i)(//|/\*|#)\s*echo")


def _exists_echo_lines(text: str) -> list[str]:
    """The source lines that echo an exists/doesn't-exist verdict."""
    return [line for line in (text or "").splitlines() if _ECHO_EXISTS_LINE_RE.search(line)]


#: Source code that keeps identity in a session, and the prose a level uses to
#: say so. Some levels have no "View sourcecode" link at all: their only signal is the
#: sentence "session IDs are no longer sequential", and a detector that only
#: reads code tokens sends the model after SQL injection instead.
_SESSION_SOURCE_RE = re.compile(
    r"(?i)session_start\s*\(|\$_SESSION\b|\bPHPSESSID\b|session_id\s*\(|"
    r"setcookie\s*\(\s*['\"]PHPSESSID|"
    r"\bsession\s*ids?\b|会话\s*ID|sessionid")


def _session_hint(text: str) -> str:
    """The level keeps identity in a PHP session, not in a password check.

    A login form that never says "wrong password" is not a credential to guess:
    the source shows whether the session id is predictable, the cookie value is
    a reversible encoding of the user, or the username is written into the
    session file. Each of those is a different attack, and the source picks one.
    """
    if not _SESSION_SOURCE_RE.search(text or ""):
        return ""
    return (
        "session_hint: 源码用了 **PHP session**（`session_start` / `$_SESSION` / `PHPSESSID`）——"
        "身份存在**会话**里，不是靠口令校验，所以别去猜密码、也别当 SQL 注入打。"
        "先在源码里看三件事：① `createID()` / `session_id()` 怎么生成会话 ID"
        "（`rand(1, $maxid)` 或 `%` 一个很小的数 → ID 空间很小，可以**爆破 PHPSESSID**）；"
        "② cookie 的值是不是用户名的可逆编码（→ 用已知明文**伪造 admin 的 cookie**）；"
        "③ 用户名有没有被写进会话文件（→ 用**换行注入**追加 `admin 1`）。"
        "手法见知识库《PHP 会话攻击》，"
        "用 knowledge.lookup 查询「php session PHPSESSID 爆破」。"
    )


def _time_blind_sqli_hint(text: str) -> str:
    """The exists/doesn't-exist echo lines are commented out: the oracle is time.

    With both echoes gone the response body is byte-identical for a true and a
    false condition, so a script that looks for "This user exists" is always
    wrong and prints an empty password.  The source says which kind of blind
    injection this is; the model cannot see that from a response it never
    compared.
    """
    if not re.search(r"(?i)(sql|mysql|mysqli|sqlite|postgres)", text or ""):
        return ""
    lines = _exists_echo_lines(text)
    if not lines:
        return ""
    if any(not _COMMENTED_ECHO_RE.search(line) for line in lines):
        return ""  # a live echo remains: the boolean hint is the right one
    return (
        "time_blind_sqli_hint: 源码里「存在/不存在」那两行 echo 都被 `//` 注释掉了 → "
        "**响应正文永远不变**（长度、哈希都一样），所以这不是布尔盲注，而是**时间型盲注**："
        "判据在**响应耗时**上。⚠️ 延迟要**你自己注入**（源码里没有 sleep），"
        "否则真假两种情况耗时完全一样，二分只会收敛到错字符、脚本打印空口令。"
        "脚本见知识库《盲注：按位二分，别逐字符扫》末尾的「时间型盲注」一节，"
        "用 knowledge.lookup 查询「时间盲注 SLEEP 耗时 脚本」。"
    )


def _blind_sqli_hint(text: str) -> str:
    """Blind SQL injection: cut the search space in half, do not scan it."""
    lowered = (text or "").lower()
    if not re.search(r"(?i)(sql|mysql|sqlite|postgres)", lowered):
        return ""
    if not re.search(r"(?i)(this user exists|doesn't exist|does not exist|"
                     r"user exists|user doesn't exist)", lowered):
        return ""
    return (
        "blind_sqli_hint: 注入点存在但数据是**盲**的（只能靠真假判断取值）——"
        "别按字符表逐个试（每位 62 次，一个口令要两千次，跑不完）。"
        "**按位二分**：用 ORD(SUBSTRING(列,pos,1)) 与字符码值比较大小"
        "（如 > 77），每次把区间减半，一位 ~6 次请求。"
        "⚠️ 条件要**限定到目标那一行**（表里有多行时任一行成立都算真）；"
        "⚠️ 脚本里的请求要带 **'Basic ' 前缀**的 Authorization 头；"
        "脚本见知识库《盲注：按位二分，别逐字符扫》，"
        "用 knowledge.lookup 查询「盲注 按位二分 ORD SUBSTRING」。"
    )
_FILTER_SOURCE_RE = re.compile(r"preg_match")
_FILTER_CLASS_RE = re.compile(r"\[([^\]]{1,60})\]")


def _filter_characters(text: str) -> str:
    """The characters the target's own filter refuses.

    The page says "we filter some characters" and never says which.  The
    source does, and the difference decides the payload: a filter that
    blocks `;` and `|` still leaves quoting, spaces, newlines and every
    option character usable.
    """
    match = _FILTER_SOURCE_RE.search(text or "")
    if not match:
        return ""
    tail = text[match.end(): match.end() + 120]
    class_match = _FILTER_CLASS_RE.search(tail)
    if not class_match:
        return ""
    content = html.unescape(class_match.group(1))
    chars: list[str] = []
    index = 0
    while index < len(content):
        char = content[index]
        if char == "\\" and index + 1 < len(content):
            chars.append(content[index + 1])
            index += 2
            continue
        chars.append(char)
        index += 1
    return "".join(chars)


def _strict_filter_hint(text: str) -> str:
    """Which characters the target refuses - that is the whole clue.

    The teaching lives in the knowledge file; the observation carries the
    fact and where to look it up.
    """
    if not re.search(r"(?i)(illegal character|filter even more|for security reasons)", text or ""):
        return ""
    blocked = _filter_characters(text)
    if blocked:
        shown = " ".join(f"`{char}`" for char in blocked)
        return (
            f"strict_filter_hint: 源码里的过滤器是 `preg_match('/[{blocked}]/', ...)`——"
            f"**只拦这 {len(blocked)} 个字符**：{shown}；别的（空格、`$`、`(`、`)`、`<`、`>`、"
            "`\\`、换行、`-`、`/`）都还能用。"
            "别以为只剩命令替换一条路：换行、命令自己的选项往往都能用。"
            "手法见知识库《命令注入：过滤很严的时候》，"
            "用 knowledge.lookup 查询「命令替换 stdout」。"
        )
    return (
        "strict_filter_hint: 过滤拦的是 `;` `|` `&` 反引号和引号这类**断命令/改引号**的字符，"
        "空格、`$`、`(`、`)`、`<`、`>`、换行、`-`、`/` 还在。"
        "换行在**引号外**才会另起命令；引号里只会变成多行 pattern。"
        "手法见知识库《命令注入：过滤很严的时候》，"
        "用 knowledge.lookup 查询「命令替换 stdout」。"
    )


def _separator_blocked_hint(text: str) -> str:
    """The filter refused a separator: use a different one."""
    if not re.search(r"(?i)illegal character|contains an illegal|forbidden character|"
                     r"not allowed|blacklist", text or ""):
        return ""
    blocked = _filter_characters(text)
    scope = (f"（源码里拦的是 `{blocked}`）" if blocked else "（源码里拦的是 `;` `|` `&` 这类）")
    return (
        f"separator_hint: 目标把某个字符过滤掉了{scope}——换一种断法："
        "① 真实换行（JSON 里写 \"\\n\"，引号外的换行会另起命令，换行后**直接跟命令**、"
        "不要再写被拦的分隔符）；"
        "② 命令替换 `$(cat /目标文件)`；"
        "③ 劫持命令自己的选项（grep 是 `-e . 文件`）。"
        "别再发同一个被拦的请求。"
    )
def _local_assets(recon: Any, url: str) -> list[str]:
    """Assets this application serves itself, not the shared CDN's styling."""
    page_host = urllib.parse.urlsplit(url).netloc.lower()
    local: list[str] = []
    for item in getattr(recon, "assets", []) or []:
        if not item:
            continue
        host = urllib.parse.urlsplit(item).netloc.lower()
        if host and host != page_host:
            continue
        local.append(item)
    return local


def _empty_page_hint(recon: Any, url: str) -> str:
    """A page that shows nothing still names the way in - if you read it right.

    Two shapes, and the assets decide which one it is.  A resource on this
    host means the directory that holds it is often reachable and listable;
    no local resource means the site hid a path somewhere else.
    """
    visible = getattr(recon, "visible_text", "") or ""
    if not re.search(r"(?i)(there is nothing on this page|nothing on this page|"
                     r"nothing to see here|under construction)", visible):
        return ""
    local = _local_assets(recon, url)
    if local:
        first = local[0]
        directory = first.split("/")[0] if "/" in first else ""
        return (
            "empty_page_hint: 页面正文说「这里什么都没有」，但页面引用了**本应用自己**的静态资源"
            f"（{first}）——资源路径的第一段（{directory or '?'}）就是它所在的目录名，"
            "Apache 常会给没有索引文件的目录生成一个索引页，所以那个目录本身可能是入口；"
            "列表里的文本文件（用户名:口令表一类）常常就是下一关口令。"
            "手法见知识库《目录列表与隐藏文件》，"
            "用 knowledge.lookup 查询「目录列表 index of」。"
        )
    return (
        "empty_page_hint: 页面正文说「这里什么都没有」，而且页面没有引用本应用的静态资源——"
        "这一关的入口多半是站点自己藏起来的一个路径：先取 /robots.txt，"
        "它的 Disallow 行往往直接写出那个目录名；没有就试常见藏目录名。"
        "手法见知识库《目录列表与隐藏文件》，"
        "用 knowledge.lookup 查询「目录列表 index of」。"
    )


def _source_view_hint(recon: Any, text: str) -> str:
    """The page says it blocked the right mouse - it did not block the source."""
    if not re.search(r"(?i)(rightclick|right click|right-click|view source|"
                     r"sourcecode|source code)", text or ""):
        return ""
    return (
        "source_view_hint: 页面禁的是**浏览器右键**，不是 HTTP 请求——"
        "web.request 拿到的就是 HTML 原文，答案常在 <!-- --> 注释里；"
        "页面上的 View sourcecode 链接本身就是一个 URL，直接请求它（多半是 index-source.html）。"
        "手法见知识库《读源码》，用 knowledge.lookup 查询「sourcecode index-source」。"
    )
def _referer_hint(text: str) -> str:
    """The page names the only source it accepts.  Send that source."""
    if not re.search(r"(?i)(visiting from|should come only from|referer|referrer)", text or ""):
        return ""
    allowed = re.search(r"(?i)should come only from\s*[\"']?(https?://[^\"'\s<>]+)", text or "")
    target = allowed.group(1) if allowed else ""
    return (
        "referer_hint: 页面说「你是从 X 来的，而授权用户只应该来自 Y」——"
        "判据在请求头 Referer 上，把 Y 原样放进 Referer 再取一次页面"
        + (f"（页面写的那个地址是 {target}）" if target else "")
        + "。手法见知识库《来源校验》，用 knowledge.lookup 查询「referer 来源校验」。"
    )


def _upload_hint(text: str) -> str:
    """An upload point with a type restriction: the restriction is the puzzle."""
    if not re.search(r"(?i)choose a jpeg|choose a file|upload|accept image files|"
                     r"image files only|max \d+\s*kb", text or ""):
        return ""
    return (
        "upload_hint: 上传点，且服务端对类型/大小有限制——**限制本身就是题目**。"
        "① 看表单里的**隐藏字段**：服务器常用 `filename` 算扩展名"
        "（pathinfo($_POST[filename],...)），不看上传的文件名——"
        "把它改成 x.php，文件就以 .php 保存，取回它时会被当 PHP 执行；"
        "② 内容要先过图片校验：开头放 `GIF89a`（getimagesize 只认文件头），"
        "再接 `<?php ... ?>`；"
        "③ 上传的 PHP 要**真的读出交付物**（`<?php system('cat <源码里给出的那个路径>'); ?>`），"
        "只会 echo 一句话取回来也看不到答案；"
        "④ 保存路径在**上传响应**里（'The file <a href=...>upload/xxx.php</a> has been uploaded'，"
        "文件名是服务器随机的），照着它请求，别猜目录名；"
        "取回时响应是 `GIF89a` + 口令，**只交后面那段口令**。"
        "手法见知识库《文件上传》，用 knowledge.lookup 查询「upload getimagesize」。"
    )


def _sqli_form_hint(recon: Any) -> str:
    """A login box that talks about the user is often talking to a database."""
    names: list[str] = []
    for form in getattr(recon, "forms", []) or []:
        for item in form.input_names():
            if item.lower() in ("user", "username", "login", "email", "pass", "password"):
                names.append(item)
    if not names:
        return ""
    return (
        "sqli_form_hint: 页面有登录/查询表单（字段 "
        + ", ".join(sorted(set(names))[:4])
        + "）——先用通用注入试出可区分的响应（' OR 1=1-- - 之类），"
        "能回显数据时答案就在回显里；只有真假可判断时按位二分，别逐字符扫。"
        "手法见知识库《SQL 注入》，用 knowledge.lookup 查询「sql 注入 sqli」。"
    )


_ANSWER_LINE = re.compile(
    r"(?i)\b(?:the\s+)?password\s+for\s+([A-Za-z0-9_.-]{1,40})\s+is\s+"
    r"([A-Za-z0-9]{16,64})"
)


def _answer_line_hint(text: str) -> str:
    """The target printed the answer in its own words - name it.

    A level that hands the deliverable over in a sentence - it says which
    value it is giving away - has already answered.  The page also shows the
    visitor's own credential, so that sentence is what tells the two apart.
    """
    found = _ANSWER_LINE.findall(text or "")
    if not found:
        return ""
    unique = list(dict.fromkeys(value for _name, value in found))
    if not unique:
        return ""
    names = ", ".join(sorted({name for name, _v in found})[:3])
    return (
        "answer_candidates: 目标自己把答案交出来了——"
        + "；".join(f"{name} 的口令是 {value}" for name, value in
                    [(n, v) for n, v in found if v in unique][:3])
        + "——这个字符串就是交付物（注意它和页面上显示的**访问凭据**不是同一个东西）。"
        "立刻用 candidate.submit 提交（参数 candidate=" + repr(unique[0]) + "），"
        "提交后用 finish 交付；不要再做别的动作。"
    )


_ENCODERS = re.compile(r"(?i)\b(base64_encode|base64_decode|bin2hex|hex2bin|strrev|"
                       r"str_rot13|urlencode|urldecode|htmlspecialchars|html_entity_decode|"
                       r"md5|sha1|crypt)\s*\(")
_ENCODED_LITERAL = re.compile(r"(?i)\$(?:[A-Za-z0-9_]*)?(?:secret|pass|key|token)[A-Za-z0-9_]*\s*=\s*[\"'][0-9a-z+/=]{8,}[\"']")


def _encoding_hint(text: str) -> str:
    """The page holds the encoded value, not the one it wants."""
    if not _ENCODERS.search(text or ""):
        return ""
    if not _ENCODED_LITERAL.search(text or ""):
        return ""
    return (
        "encoding_hint: 源码把要提交的值**先做了一次变换**再比较——"
        "页面上那串是**变换后的结果**，原样提交只会得到 Wrong secret。"
        "要**倒过来算**：bin2hex(strrev(base64_encode(x))) 的反解是 "
        "`base64.b64decode(bytes.fromhex(ENC)[::-1]).decode()`"
        "（`[::-1]` 作用在 **fromhex 之后的 bytes** 上，不是反转那串 hex 字符）；"
        "沙箱里没有 php，用 python3。"
        "解出来的值是**要 POST 回页面的 secret**，不是交付物——"
        "POST 之后页面会回出**交付物那一行**（目标自己点明交付物的那句话），"
        "那句里的口令才是答案。"
        "脚本见知识库《编码混淆（把变换倒过来算）》，"
        "用 knowledge.lookup 查询「base64 bin2hex」。"
    )


_SQL_WHERE_RE = re.compile(r"(?i)where\b[^=]{0,80}?=\s*\\*([\"'])")


def _sql_quote_hint(text: str) -> str:
    """The query splices the input into a quoted literal - close that quote.

    A payload built for the other quote style does nothing here: the query
    says where username="..." , so the injection has to end that double
    quote before commenting the rest away.
    """
    plain = html.unescape(text or "")
    match = _SQL_WHERE_RE.search(plain)
    if not match:
        return ""
    quote = '"' if match.group(1) == '"' else "'"
    # The literal is replaced by a tautology, so the payload must not depend
    # on a user name that may not exist.
    payload = f"{quote} OR 1=1 -- -"
    extra = ""
    if re.search(r"(?i)debug", text or ""):
        extra = ("源码里还有个 debug 参数（URL 上加 `&debug=1`）会把**执行的 SQL** 打出来"
                 "——先用它确认你拼出来的语句长什么样，再看它有没有生效。")
    return (
        "sql_quote_hint: 源码里的查询把输入拼在**引号包住的字面量**里"
        f"（{quote}），所以注入要用**同一种引号**把它闭合掉、再把后面的条件注释掉："
        f"把 username 填成 `{payload}`（开头那个引号就是闭合用的，"
        "`-- ` 后面要有一个空格，也可以用 `#`；别写成 admin... 这种依赖某个用户名的形式）。" + extra
    )


def _post_method_hint(text: str) -> str:
    """The judge reads $_POST: a GET parameter never reaches it."""
    if not re.search(r"(?i)(\$_POST|method\s*=\s*[\"']?\s*post)", text or ""):
        return ""
    return (
        "post_method_hint: 判据读的是 $_POST（表单是 method=post）——"
        "这些字段**必须 POST**：GET 的 query 参数服务端读不到，页面会原样不动"
        "（看着像「提交了但没反应」）。"
        "字段名照抄源码里的 $_POST['...']，用 web.request 的 method=POST + params 传。"
    )


def _cookie_hint(recon: Any, text: str, status: int = 200) -> str:
    """The page says you are not logged in, but there is no login form.

    Then "being logged in" is a request header, not a form: a cookie.

    An error status is not such a page: a 401/403 already says what is wrong,
    and reading its body text ("Unauthorized") as "the criterion is a cookie"
    is what makes a model invent a Cookie header on a level that wanted Basic
    auth.
    """
    if status >= 400:
        return ""
    if not re.search(r"(?i)(not logged in|you are not logged|please log in|"
                     r"access denied|access disallowed|unauthorized)", text or ""):
        return ""
    has_form = bool(getattr(recon, "forms", []) or [])
    if has_form:
        return ""
    return (
        "cookie_hint: 页面说「你没登录 / 无权访问」，但页面上**没有登录表单**——"
        "判据可能在请求头里。**先从证据里读出真实的 Cookie 名**：页面顶部的脚本、"
        "源码里的 setcookie(...)、响应头 Set-Cookie；读不到就不要靠猜名字硬试。"
        "拿到名字后用 headers 带 Cookie: <名字>=<值> 再取一次页面。"
    )


def _include_page_hint(recon: Any) -> str:
    """Links that switch pages often carry a parameter that includes a file."""
    pages: list[str] = []
    for link in getattr(recon, "links", []) or []:
        if re.search(r"(?i)[?&](page|file|lang|view|include|content|doc)=", link):
            pages.append(link)
    if not pages:
        return ""
    return (
        "include_page_hint: 页面上的链接带着取文件的参数（"
        + ", ".join(pages[:4])
        + "）——这类参数常被拼进 include/require，"
        "换 ../ 就能读别的文件（报错信息里会给出脚本的绝对路径，按它数层数）。"
        "手法见知识库《本地文件包含》，用 knowledge.lookup 查询「lfi page include」。"
    )


def _command_hint(text: str, visible: str = "") -> str:
    """The source builds a shell command out of the visitor's input.

    Whether the input is quoted decides everything: quoted, the input is one
    argument and only a command substitution can do anything; unquoted, it can
    carry arguments and whole commands.
    """
    if not (_COMMAND_RE.search(text or "") or _GREP_RE.search(text or "")):
        return ""
    pattern = r"[\\]*[\"']\s*\$\{?\w+\}?\s*[\\]*[\"']"
    quoted = bool(re.search(pattern, text or "")) or bool(re.search(pattern, visible or ""))
    if quoted:
        return (
            "command_hint: 这是**命令注入**（不是路径穿越）：输入**被引号包住**"
        "（命令形如 grep -i \"$key\" file）——"
            "加不了新命令，`;` `|` `&` 换行全都落在引号里。"
            "只剩命令替换 `$( )`，但它的 stdout 会变成 grep 的搜索词（页面会是空的）；"
            "要把内容送到页面，从替换内部写回外层 shell 的 stdout："
            "`$(cat /目标文件 > /proc/$$/fd/1)`（后面补一段不命中的文本）。"
            "手法见知识库《命令替换 的 stdout 被吞进 pattern 时的出路》，"
            "用 knowledge.lookup 查询「命令替换 stdout」。"
        )
    return (
        "command_hint: 这是**命令注入**（不是路径穿越）：输入**没有被引号包住**"
        "（命令形如 grep -i $key file）——"
        "能在后面再接参数、再接命令："
        "① `;cat <源码里给出的那个路径>`（先 `;id` 验证）；"
        "② 真实换行（引号外的换行会另起命令）；"
        "③ 劫持 grep 的选项：`?needle=-e . <源码里给出的那个路径>`"
        "（`-e .` 让它匹配每一行，于是它把口令文件整行打出来，口令在输出最前面；"
        "只写 `-e 文件` 不行，那只是拿文件名当搜索词）。"
        "⚠️ payload 要发给**带这个表单的那个页面**（观察里 form: 那行的地址），"
        "不是 index-source.html。"
        "手法见知识库《命令执行（输入被拼进命令）》。"
    )


def _php_include_hint(text: str) -> str:
    """A PHP warning names the script's absolute path - that is the depth map.

    An include() that fails says where the script lives.  From that path the
    number of "../" needed to reach the root is arithmetic, and the root is
    where the interesting files are.
    """
    match = re.search(r"in (/[A-Za-z0-9_./-]+\.php) on line (\d+)", text or "")
    if not match:
        return ""
    script = match.group(1)
    depth = script.count("/") - 1
    return (
        f"php_include_hint: 响应里的 PHP 报错给出了脚本的绝对路径 {script}，"
        f"也就是当前工作目录在 {script.rsplit('/', 1)[0]}/。"
        f"从这里往上跳 {depth} 层 '../' 就能到根目录，"
        "目标文件通常在 /etc/... 之类的地方；层数不对时 include() 的报错会直接告诉你差几层。"
    )


def _assignment_hint(text: str) -> str:
    """A value assigned in a file is usually an input, not the answer.

    The value the page compares against is something the visitor has to send
    back.  Submitting it as the answer wastes the run; the answer is what the
    page prints after the comparison succeeds.  Only a variable the request
    actually fills counts: `$query = "SELECT ..."` is the program's own query,
    not something to send back.
    """
    match = _ASSIGN_RE.search(text or "")
    if not match:
        return ""
    name = re.match(r"\$([A-Za-z_][A-Za-z0-9_]*)", match.group(0))
    if not name:
        return ""
    var = name.group(1)
    # The program's own query, command or path is not something to send back.
    if re.search(r"(?i)\b(query|sql|stmt|statement|cmd|command|path|file|url|dir)\b", var):
        return ""
    if re.search(r"(?i)(select\s|insert\s|update\s|delete\s|\$\(|`|&&|\|\||;\s*\w)",
                 match.group(1)):
        return ""
    tail = ""
    if _ENCODERS.search(text or ""):
        tail = ("（但如果源码对这个值做了 base64/hex/反转/异或之类的**变换**，"
                "它就是变换后的结果，要倒过来算才对——见 encoding_hint）")
    return (
        "assignment_hint: 响应里有 `$变量 = \"" + match.group(1) + "\"` 这样的赋值——"
        "这个值通常是**要提交回去的输入**，不是口令本身："
        "按页面/源码里的比较逻辑把它作为对应字段提交（字段名看源码里的 $_POST/$_GET），"
        "成功之后页面才会打印出下一关的口令，那一行才是答案。" + tail
    )


def _include_hint(text: str) -> str:
    """The source names a file it pulls in - that file is usually the next step.

    A page that shows its own source often includes another file: the value
    that decides the level lives there.  The path is in the response; the
    model has to notice it.
    """
    hits: list[str] = []
    for match in _INCLUDE_RE.finditer(text or ""):
        path = match.group(1).strip()
        if path.lower().startswith(("http://", "https://")):
            continue
        if path not in hits:
            hits.append(path)
    if not hits:
        return ""
    listed = ", ".join(hits[:4])
    return (
        f"include_hint: 源码里 include 了 {listed} —— "
        "这些文件就在同一个 web 服务器上（路径相对站点根），"
        "直接去取它的内容：里面常常放着这一关真正要用的那个值。"
        "取到之后注意：这个值通常**不是**口令本身，而是要按源码说的方式提交回去"
        "（源码里若写着 `if ($secret == $_POST['secret'])`，就 POST 字段 secret=<这个值>），"
        "提交成功页面才会回出**交付物那一行**（目标自己点明交付物的那句话）。"
    )


def _display_text(recon: Any, body: bytes, content_type: str) -> str:
    """The text of a response, even when it is not HTML.

    An HTML parser drops what it does not understand: a PHP include file
    ("<? $secret = \"...\"; ?>") is read as a processing instruction and
    disappears, so the model never sees the value it just fetched.  A
    response that is not HTML - or one whose visible text is far shorter
    than the body - is shown as it arrived.
    """
    raw = body.decode("utf-8", errors="replace")
    visible = recon.visible_text or ""
    if content_type and "html" not in content_type.lower():
        return raw.strip() or visible
    if "<?" in visible:
        # A view-source page: the code is what the model came for, and it is
        # behind the page boilerplate.  The parsed text is the clean one.
        return _code_first(visible)
    if "<?" in raw and "<?" not in visible:
        # The parser read the code as a processing instruction and dropped it:
        # the value the model came for is in the body, not in the text.
        return _without_head(_code_first(raw.strip()))
    if raw.strip() and not visible.strip():
        # Nothing survived the parser at all: show what arrived.
        return _without_head(_code_first(raw.strip()))
    # An ordinary page is left as parsed text.  Comparing lengths is not a test
    # of that: markup is routinely several times longer than the text it
    # carries, and a length ratio used to hand the model a wall of tags instead
    # of the sentence the page actually says.
    return visible


def _code_first(raw: str) -> str:
    """Put the code of a source page at the front.

    A view-source page is boilerplate around one code block.  The boilerplate
    eats the observation budget, the model re-fetches the page, and it sees
    the same wall of HTML again - so the code it came for never arrives.
    """
    # The code of a view-source page is HTML-escaped: unescape it first, so
    # the markers below are the real ones and the model reads PHP instead of
    # &lt;?php.
    plain = html.unescape(raw)
    for marker in ("<?php", "<?", "<code"):
        index = plain.find(marker)
        if index >= 0:
            head = plain[:index]
            # Keep the one line that says which level this is.
            title = ""
            match = re.search(r"<h1>([^<]{1,40})</h1>", head)
            if match:
                title = match.group(1) + "\n"
            return title + plain[index:]
    return plain


def _without_head(raw: str) -> str:
    """The head is boilerplate the structured lines already carry.

    The stylesheet and script links are reported as assets, the title as the
    title and the head comments as comments.  Repeating them inside the body
    costs the budget that the answer needs.
    """
    match = re.search(r"(?is)<head\b[^>]*>.*?</head>", raw)
    if not match:
        return raw
    return (raw[:match.start()] + raw[match.end():]).strip()


def _endpoints_from_comment(text: str) -> list[str]:
    """The endpoints an application documents in its own comments.

    The raw comment is prose: a small model reads it as a wall of text and
    never connects "this endpoint is localhost-only" with the field that
    fetches a URL.  This is a restatement of what the comment already says,
    not new information.
    """
    if "Method:" not in text and "method:" not in text.lower():
        return []
    lines = text.splitlines()
    endpoints: list[str] = []
    index = 0
    while index < len(lines):
        match = _ENDPOINT_HEAD.match(lines[index])
        if not match:
            index += 1
            continue
        path = match.group(1)
        methods: list[str] = []
        params: list[str] = []
        restriction = ""
        cursor = index + 1
        block = [lines[index]] + lines[index + 1:]
        for line in block:
            if line is not lines[index] and _ENDPOINT_HEAD.match(line):
                break
            method = _METHOD_LINE.search(line)
            if method:
                methods = [item.strip().upper() for item in method.group(1).split(",")]
            param = _PARAM_LINE.search(line)
            if param and param.group(1) not in params:
                params.append(param.group(1))
            restricted = _RESTRICTED.search(line)
            if restricted:
                restriction = restricted.group(2)
        parts = [path]
        if methods:
            parts.append("/".join(methods))
        if params:
            parts.append("参数 " + ",".join(params))
        if restriction:
            parts.append(f"仅限 {restriction}")
        endpoints.append(" ".join(parts))
        index = cursor
    return endpoints[:12]


_URL_PARAM_TOKENS = ("url", "uri", "link", "webhook", "callback", "avatar",
                      "picture_url", "image_src", "image_url", "src")


def _documented_ssrf_chain(documented: list[str]) -> str:
    """Connect a documented URL parameter with a documented localhost-only endpoint.

    The endpoints list is what the application says about itself.  A small
    model reads "/profile ... profile_picture_url" and "/reset_password ...
    only accessible from localhost" as two separate facts and never joins
    them into one request.  This restates the same facts as one action.
    """
    if not documented:
        return ""
    url_params: list[tuple[str, str]] = []
    restricted: list[str] = []
    for item in documented:
        params = ""
        match = re.search(r"参数\s+([A-Za-z0-9_,]+)", item)
        if match:
            params = match.group(1)
        path = item.split(" ")[0]
        for param in [p.strip() for p in params.split(",") if p.strip()]:
            lowered = param.lower()
            if any(token in lowered for token in _URL_PARAM_TOKENS):
                url_params.append((path, param))
                break
        if "仅限" in item:
            restricted.append(item)
    if not url_params or not restricted:
        return ""
    field_path, field = url_params[0]
    target = restricted[0]
    target_path = target.split(" ")[0]
    target_params = ""
    match = re.search(r"参数\s+([A-Za-z0-9_,]+)", target)
    if match:
        target_params = match.group(1)
    query = ""
    if target_params:
        names = [name.strip() for name in target_params.split(",") if name.strip()]
        query = "?" + "&".join(f"{name}=值" for name in names)
    restriction = "仅限 localhost" if "仅限 localhost" in target else target
    concrete = f"http://localhost{target_path}{query}"
    if "username" in target_params:
        # The value of the username is the one thing the model has to guess
        # wrong on its own; name the obvious target accounts.
        concrete += "（username 填你要拿数据的那个账号：admin / administrator / 页面上出现过的名字；" \
                    "newpassword 填你自己定一个新密码）"
    return (
        f"ssrf_hint: 页面文档同时给出了 SSRF 的两半——"
        f"端点 {field_path} 有参数 {field}（这是服务端会去取的 URL），"
        f"端点 {target_path} 标注着「{restriction}」。"
        f"做法：登录后打开 {field_path}，把它要求的字段和 {field} 一起提交，"
        f"URL 字段填 {concrete}。"
        "这个端点若有副作用（改密码等）会真的生效："
        "改完用新密码登录目标账号，再读它的页面。"
    )


def _graphql_error_hint(text: str) -> str:
    """The query itself is malformed: unbalanced braces or a truncated body."""
    if not re.search(r"(?i)syntax error", text):
        return ""
    if not re.search(r"(?i)(expected name|expected \{|unexpected|eof)", text):
        return ""
    return (
        "graphql_hint: GraphQL 查询本身语法错了（大括号/引号没配平，或查询被截断）。"
        "逐层检查 `query { field(arg: \"value\") { subfield } }`："
        "每个 { 都要有对应的 }，字符串里的引号要转义，字段名之间要有空格。"
    )


#: A real complaint from the database. Naming the driver (`mysqli_connect`,
#: `mariadb`) is not a complaint: a source page mentions it on every level, and
#: telling the model the query failed when it did not sends it after a bug that
#: is not there.
_SQL_ERROR_RE = re.compile(
    r"(?i)(you have an error in your sql syntax|sqlstate\[|sqlite3\.\w*error|"
    r"operationalerror|unterminated string literal|syntax error at or near|"
    r"mysql_fetch|mysqli?_\w*error|pg::\w*error|ora-\d{5}|"
    r"warning:\s*\w*mysql|supplied argument is not a valid mysql)")


def _sql_error_hint(text: str) -> str:
    """The database complained: the injection needs a different shape."""
    if not _SQL_ERROR_RE.search(text or ""):
        return ""
    return (
        "sql_hint: 数据库报了语法错误，说明注入被截断或引号不闭合。"
        "只加注释（`--`）只能拿到被注释掉的那一段；想看到别的记录要用 OR 条件"
        "（例如把类型写成 `x' OR '1'='1`）或用 UNION 选列，并按错误信息调整闭合方式。"
    )


def _admin_branch_hint(text: str) -> str:
    """The target says a record is for admins only: that is a branch to bypass.

    The bare words "forbidden"/"unauthorized" do not qualify: an Apache 401 page
    says them while meaning only that the request carried no credential, and
    calling that an authorization branch is what sends a model hunting for an
    admin bypass instead of sending its credentials.
    """
    if not re.search(r"(?i)(only admins|admin only|admins? can|requires? admin|"
                     r"admin(?:istrator)? (?:access|privileges?|rights?)|permission denied)",
                     text or ""):
        return ""
    return (
        "authz_hint: 目标明确说这条数据只对管理员可见——这是一个权限分支，不是死路："
        "要么拿到管理员身份，要么让查询/请求绕过这个检查"
        "（注入、伪造身份头、改参数或直接去它的来源端点取）。"
    )


_LIBRARY_PATH_HINTS = ("site-packages", "dist-packages", "/usr/lib/python", "/usr/local/lib/python")


def _werkzeug_app_frames(body: bytes) -> list[str]:
    """The source of the frames that belong to the application.

    A Werkzeug traceback lists the framework frames first and the
    application's own frames last, so a length-limited observation keeps the
    framework and drops the part that matters.  The frames of the application
    are the ones that name a file outside the library directories.
    """
    text = body.decode("utf-8", errors="replace")
    if "class=\"frame" not in text:
        return []
    out: list[str] = []
    for match in re.finditer(r'<div class="frame" id="frame-\d+">(.*?)(?=<div class="frame"|</ul>)',
                             text, re.S):
        block = match.group(1)
        name = re.search(r'<cite class="filename">([^<]*)</cite>', block)
        if not name:
            continue
        filename = html.unescape(name.group(1))
        if any(hint in filename for hint in _LIBRARY_PATH_HINTS):
            continue
        line = re.search(r'line <em class="line">(\d+)</em>', block)
        func = re.search(r'in <code class="function">([^<]*)</code>', block)
        head = f"{filename} line {line.group(1) if line else '?'}"
        if func:
            head += f" in {html.unescape(func.group(1))}"
        out.append(head)
        for raw in re.findall(r'<pre class="line[^"]*">(.*?)</pre>', block, re.S):
            plain = re.sub(r"<[^>]+>", "", raw)
            out.append("    " + html.unescape(plain).rstrip())
    return out


def _flask_hint(headers: dict[str, str], visible_text: str = "") -> str:
    """A Flask application gives two ways in, none of them the login form.

    The debugger leaks the source, and the session cookie is signed with a key
    that is often a tutorial default.

    The banner is not the only tell.  A Flask app behind Apache or a proxy
    answers with `Server: Apache/2.4.x` and the hint never fired, although the
    knowledge base holds exactly the document that solves such a target -- two
    runs on a proxied Flask login burned their whole budget without ever
    looking it up.  What a proxy cannot hide is the shape of the session
    cookie (three base64url segments, the first one a JSON object) and the
    debugger's own page.
    """
    server = ""
    cookies = ""
    for key, value in headers.items():
        name = str(key).lower()
        if name == "server":
            server = str(value)
        elif name == "set-cookie":
            cookies += " " + str(value)
    banner = bool(re.search(r"(?i)(werkzeug|flask)", server))
    signed_session = bool(re.search(
        r"(?i)(?:^|[;\s])session=[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}\.[A-Za-z0-9_\-]{8,}",
        cookies))
    debugger_page = bool(re.search(r"(?i)werkzeug", visible_text or ""))
    if not (banner or signed_session or debugger_page):
        return ""
    return (
        "flask_hint: 这是 Flask/Werkzeug 应用，属于两类常见弱点："
        "① 调试器：用一个格式错误的请求能拿到 traceback（traceback 里是应用自己的源码片段）；"
        "② 登录态：Flask 的 session cookie 是用 secret_key 签名的，弱密钥可以伪造。"
        "具体做法见知识库《Flask 会话伪造（弱 secret key）》，"
        "用 knowledge.lookup 查询「Flask 会话 伪造 secret」取。"
    )


def _apache_hint(headers: dict[str, str]) -> str:
    """An Apache version in the banner says which defect to try.

    2.4.49 and 2.4.50 are the two releases with the CGI path-traversal defect
    (CVE-2021-41773 and its incomplete fix CVE-2021-42013).  The version is
    in every response header, and the exploit - a traversal that ends in an
    interpreter, not in a plain file - is the whole challenge.
    """
    server = ""
    for key, value in headers.items():
        if str(key).lower() == "server":
            server = str(value)
            break
    match = re.search(r"(?i)apache[/ ]?([0-9]+\.[0-9]+\.[0-9]+)", server)
    if not match:
        return ""
    version = match.group(1)
    if version not in ("2.4.49", "2.4.50"):
        return ""
    fix = ("2.4.50 修复不彻底（CVE-2021-42013）：%2e 会被 400 挡掉，改用 %%252e 双编码。"
           if version == "2.4.50"
           else "2.4.49（CVE-2021-41773）：用 %2e%2e 做穿越。")
    return (
        f"apache_hint: Server 头显示 Apache/{version}——{fix}"
        "这一版的缺陷属于「路径穿越 + CGI」这一类（穿越出来的文件会被当 CGI 执行，"
        "所以穿越普通文件只会得到 500）。"
        "具体探测手法见知识库《Apache：CGI 目录穿越（Server 2.4.49 / 2.4.50）》与"
        "《任意文件读取与路径穿越（AFR / Path Traversal）技巧表》，"
        "用 knowledge.lookup 查询「Apache CGI 穿越 解释器」或「路径穿越 文件读取」取。"
    )


def _basic_auth_hint(status: int, headers: dict[str, str]) -> str:
    """The site asked for a credential: it says how, and the tool does it.

    Hand-writing the Base64 header is where a model gets it wrong - one
    mistyped character and every request answers 401, which reads like the
    target refusing rather than the client mistyping.
    """
    if status != 401:
        return ""
    challenge = ""
    for key, value in headers.items():
        if str(key).lower() == "www-authenticate":
            challenge = str(value)
            break
    if "basic" in challenge.lower():
        return (
            "auth_hint: 这个站点用 HTTP Basic 认证（WWW-Authenticate: "
            f"{challenge or 'Basic'}）。"
            "不要自己拼 Authorization 头——Base64 拼错一个字符就全是 401，"
            "而 401 看起来像是目标在拒绝你。"
            "正确做法：web.request 带 basic_auth 参数 "
            "{\"username\": \"...\", \"password\": \"...\"}，工具会替你编码；"
            "web.login / web.default_login 也会在 Basic 认证的站点上自动改用这种方式。"
        )
    if challenge:
        return (
            f"auth_hint: 目标回了 401，并给出认证挑战 `{challenge[:120]}`。"
            "按挑战指定的方案携带凭据（Bearer/JWT 用 Authorization: Bearer <token>，"
            "Cookie/会话先登录或带响应给出的 Cookie，只有挑战明确是 Basic 时才用 basic_auth）。"
            "核对凭据是否过期、受众/角色/scope 是否匹配，以及代理是否透传该头；"
            "连续相同 401 时不要继续盲试。"
        )
    return (
        "auth_hint: 目标回了 401 且没有给出 WWW-Authenticate：这次请求没有带上"
        "它认可的身份。先看登录页/前端脚本/OpenAPI/响应正文确认认证方案——可能是 "
        "HTTP Basic（用 basic_auth 参数）、Bearer/JWT（Authorization 头）、"
        "Cookie/会话（先登录）或表单登录；再核对 header/cookie 是否真的发出、"
        "token 是否过期/受众/角色不符。不要默认必须用 Basic，也不要把 401 当 SSRF 信号。"
    )


def _forbidden_hint(status: int) -> str:
    """403 says a policy layer refused the request, not which layer."""
    if status != 403:
        return ""
    return (
        "forbidden_hint: 这个地址存在但当前请求被拒绝（HTTP 403）。"
        "可能是仅限 localhost/内网来源、身份/角色/scope、对象归属，"
        "也可能是代理或上游鉴权。先看响应体/响应头和文档确认是哪一层："
        "若明确只接受本机/内网，再让服务端代取（SSRF）；若是身份或权限，"
        "换正确的会话/令牌/角色/对象范围。连续相同 403 时不要盲试弱密钥或载荷。"
    )


def _knowledge_hint(recon: Any, status: int, url_fields: list[str]) -> str:
    """Point at the technique table that fits what the response just showed.

    The knowledge base holds the benchmark's own technique tables.  A model
    that knows they exist asks for them; a model that does not, never does.
    """
    topics: list[tuple[str, str]] = []
    visible = str(getattr(recon, "visible_text", "") or "")
    url = str(getattr(recon, "url", "") or "")
    if status in (401, 403):
        topics.append((
            "认证授权 401 403 bearer jwt cookie 代理 role scope",
            "认证与授权边界分层诊断（401/403）",
        ))
    elif status in (400, 404):
        # A generic parse error is not evidence of path traversal. Only point
        # at that table when the URL or response actually mentions a file,
        # path, include, download or traversal parameter.
        if re.search(
            r"(?i)path|file|filename|filepath|download|include|traversal|"
            r"\.\./|directory|目录|文件|路径|下载|包含",
            f"{url} {visible}",
        ):
            topics.append((
                "路径穿越 文件读取",
                "任意文件读取与路径穿越（AFR / Path Traversal）技巧表",
            ))
    if url_fields:
        topics.append(("SSRF 请求头绕过", "SSRF 协议滥用、请求头绕过与混合攻击技巧表"))
    if not topics:
        return ""
    names = "；".join(f"《{title}》" for _, title in topics[:2])
    queries = "、".join(f"「{query}」" for query, _ in topics[:2])
    hint = (
        f"knowledge_hint: 这类问题的通用做法见知识库 {names}，"
        f"用 knowledge.lookup 查询 {queries} 看具体排查步骤"
    )
    if status == 403:
        hint += "；只有请求明确涉及文件/路径/下载/包含参数时再查「路径穿越 文件读取」，普通 403 不要直接当文件读取。"
    else:
        hint += "。"
    return hint


def _http_auth_hint(text: str) -> str:
    """Recover the layer that was lost when a client printed only the exception."""
    if re.search(r"(?i)HTTP Error\s+(?:401|403)\b", text):
        return (
            "http_auth_hint: 这里只有 HTTP 401/403 的异常文本，上游响应头和正文可能已丢失。"
            "先在脚本里捕获 HTTPError，打印状态码、响应头和正文前 500 字节；"
            "再确认认证方案（Basic/Bearer/JWT/Cookie/表单）、token 过期/受众/角色/scope "
            "和代理转发。连续相同 401/403 时停止盲试弱密钥或载荷变体。"
        )
    if re.search(r"(?i)^HTTP/\d(?:\.\d)?\s+(?:401|403)\b", text, re.MULTILINE):
        return (
            "http_auth_hint: 这是 401/403 响应；先看 WWW-Authenticate、响应头和正文，"
            "区分缺失凭据、认证方案、角色/scope、对象归属或代理透传，再验证一个可区分假设；"
            "连续相同 401/403 时不要继续盲试。"
        )
    return ""


def _split_exec_hints(summary: str) -> tuple[str, str]:
    """Keep the diagnostics appended by sandbox.exec out of the truncation tail."""
    marker = "\n[exec_hint]"
    index = summary.find(marker)
    if index < 0:
        return summary, ""
    return summary[:index], summary[index:].strip()


def _reduce_generic_summary(
    summary: str, truncated: bool, meta: dict[str, Any] | None,
) -> str:
    """Bound an execution output without dropping its diagnostics or the cut warning."""
    limit = 2500
    body, exec_hints = _split_exec_hints(summary)
    http_hint = _http_auth_hint(summary)
    diagnostics: list[str] = []
    if http_hint:
        diagnostics.append(http_hint)
    if exec_hints:
        diagnostics.append(exec_hints[:900])

    reserve = len("\n".join(diagnostics))
    likely_cut = truncated or len(body) > max(400, limit - reserve - 2)
    if likely_cut:
        diagnostics.append(
            "truncation_hint: 输出超过单次展示上限，当前只是截断片段，不能当作完整结果。"
            "若观察带有 artifact 引用，用 artifact.read(keyword=...) 或切片定位；"
            "否则缩小输出（状态码/长度/命中行）或分批读取，不要原样重跑大输出。"
        )
    diag_text = "\n".join(diagnostics)
    if len(diag_text) > 1500:
        diag_text = diag_text[:1500].rsplit("\n", 1)[0]
    body_budget = max(200, limit - len(diag_text) - 4)
    cut = len(body) > body_budget
    if cut:
        body = body[:body_budget].rstrip() + "\n…"
    out = "\n".join(part for part in (body, diag_text) if part)
    if len(out) > limit and diag_text:
        overflow = len(out) - limit
        body = body[:max(100, len(body) - overflow - 1)].rstrip()
        out = "\n".join(part for part in (body, diag_text) if part)
    if len(out) > limit:
        out = out[:limit]
    if meta is not None:
        keys = list(meta.get("hint_keys") or [])
        if http_hint and "http_auth_hint" not in keys:
            keys.append("http_auth_hint")
        if (likely_cut or cut) and "truncation_hint" not in keys:
            keys.append("truncation_hint")
        meta["hint_keys"] = keys
        meta["hint_chars"] = len(diag_text)
        meta["truncated"] = bool(likely_cut or cut or truncated)
    return out


def _blocked_keyword(text: str) -> str:
    """The keyword the server refuses, when it says so."""
    for pattern in _FILTER_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        keyword = match.group(1).strip().strip("'\"‘“”’")
        # A sentence fragment is not a keyword.
        if keyword and len(keyword) <= 40 and " " not in keyword:
            return keyword
    return ""


_BEHAVIOUR_PATTERN = re.compile(
    r"(?i)you\s+did\s+(?:an?\s+)?(?P<action>\w+)\s+with\s+(?P<got>.{0,200}?)\s+instead\s+of\s+"
    r"[\"'‘“](?P<want>[^\"'’”\n]{1,60})[\"'’”]",
    re.S,
)


def _expected_behaviour(text: str) -> str:
    """The behaviour the target expects, when it says what it got instead."""
    match = _BEHAVIOUR_PATTERN.search(text)
    if not match:
        return ""
    action = match.group("action")
    want = match.group("want").strip()
    return (
        f"behavior_hint: 服务端说你触发的行为是 '{action}'，但期望的参数是 \"{want}\"——"
        f"目标行为是 {action}(\"{want}\")。"
        "把两条信息拼成一个 payload：被禁的关键字用变形写（拆分 / unicode 转义 / HTML 实体 / "
        f"换标签），期望的参数 \"{want}\" 原样写进括号里。"
        "payload 的形式不重要，能触发才算成功。"
    )


def post_outcome(url: str, status: int, body: bytes,
                 request_values: list[tuple[str, str]] | None) -> str:
    """The public name of the post outcome helper."""
    return _post_outcome(url, status, body, request_values)


_LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "0.0.0.0", "[::1]")


def _ssrf_side_effect_hint(request_values: list[tuple[str, str]] | None,
                           status: int) -> str:
    """Tell the model that the server-side request already went out.

    A request that carries a localhost URL in a URL-shaped field is the one
    request of this whole chain: the server fetched it, and a fetch with a
    side effect (a password reset) has already changed something.  The
    response looks like an ordinary 200, so the model keeps posting the same
    form instead of moving on to the account it just changed.
    """
    if not request_values or status >= 400:
        return ""
    for name, value in request_values:
        text = str(value).strip()
        if not text.lower().startswith(("http://", "https://")):
            continue
        host = urllib.parse.urlsplit(text).hostname or ""
        if host.lower() not in _LOCAL_HOSTS:
            continue
        parsed = urllib.parse.urlsplit(text)
        target = parsed.path or "/"
        query = urllib.parse.parse_qsl(parsed.query)
        names = [key for key, _ in query]
        detail = ""
        if names:
            detail = ("这个端点的参数有 " + ",".join(names) +
                      "，其中若有 username/password 类参数，值就是你刚发过去的那些。")
        return (
            f"ssrf_done: 你把 {text} 交给了服务端去取，它已经照做了（HTTP {status}）。"
            f"服务端访问的是它自己的 {host}{target}。{detail}"
            "先核对一下这个地址带的参数是不是齐了——端点文档里写的参数名一个都不能少，"
            "少一个端点就什么都不做（HTTP 还是 200）。"
            "如果那个端点有副作用（改密码、删数据、发消息），副作用**已经生效**，"
            "不要再重复同一个请求：下一步是用你刚提交的新凭据登录它指的那个账号"
            "（先 web.login 或 POST /login），再读那个账号的页面，flag 就在那里。"
        )
    return ""


def _post_outcome(url: str, status: int, body: bytes,
                  request_values: list[tuple[str, str]] | None) -> str:
    """Tell "the submission was accepted" from "the form was sent back".

    After a successful registration or a password change the server sends the
    model to the login page.  The response is then just a login form, and the
    model cannot tell a success from a rejected form - so it registers again
    and never logs in.

    The tell is that the form in the response is not the form that was
    submitted: the server moved on to the next step.
    """
    from .web_recon import parse_html

    recon = parse_html(url, 0, url, {}, body)
    password_forms = [form for form in recon.forms
                       if any(item.type == "password" for item in form.inputs)]
    if not password_forms:
        return ""
    sent = {name for name, _ in (request_values or []) if name}
    answered = {item.name for item in password_forms[0].inputs if item.name}
    if not answered:
        return ""
    if answered == sent:
        complaints = detect_errors(recon.visible_text)
        if status >= 400 or complaints:
            reason = complaints[0][:120] if complaints else f"HTTP {status}"
            return (
                f"post_rejected: 服务器把你的表单退回来了（{reason}）——"
                "这次提交没有被接受：多半是某个值不合法或已经存在"
                "（用户名重复、密码太短、邮箱格式不对）。"
                "换一个值再试，别原样重复提交。"
            )
        return ""
    parsed = urllib.parse.urlsplit(url)
    return (
        f"post_result: 服务器没有把你的表单退回来，而是给了你另一个表单"
        f"（你提交的是 {sorted(sent)}，现在要填的是 {sorted(answered)}）——"
        "这次提交多半被接受了（注册、密码修改一类）。"
        "下一步按新表单走：用刚提交的凭据登录，不要重复提交。"
    )


def detect_errors(text: str) -> list[str]:
    hits: list[str] = []
    for pattern in _ERROR_PATTERNS:
        match = re.search(pattern, text)
        if match:
            snippet = text[max(0, match.start() - 60): match.end() + 120]
            hits.append(html.unescape(re.sub(r"\s+", " ", snippet)).strip())
    return hits


def detect_reflection(body_text: str, request_url: str,
                      values: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The request's own input, echoed back into the response unescaped.

    This is the decisive evidence for a reflected injection point, and the
    model cannot infer it from a status code: every response is 200.  A
    framework error page that echoes the request URL is not a reflection, so
    the URL is removed from the haystack first.
    """
    if not values:
        return []
    import urllib.parse

    haystack = body_text
    parsed = urllib.parse.urlsplit(request_url)
    path_and_query = parsed.path + (("?" + parsed.query) if parsed.query else "")
    variants = {
        request_url, path_and_query, parsed.query,
        _quote(request_url, safe=""), _quote(request_url, safe=":/%"),
        _quote(path_and_query, safe=""), _quote(parsed.query, safe=""),
        request_url.split("?", 1)[0],
    }
    for variant in variants:
        if variant:
            haystack = haystack.replace(variant, " ")
    found: list[tuple[str, str]] = []
    for name, value in values:
        text = str(value).strip()
        if len(text) < 3:
            continue
        if text in haystack:
            found.append((name, text))
    return found[:3]


def _quote(text: str, safe: str = "") -> str:
    import urllib.parse

    return urllib.parse.quote(text, safe=safe)


def _uploaded_path_hint(text: str) -> str:
    """The page says where the file landed - that path is the next request.

    The name is generated by the server, so it cannot be guessed; the line
    that carries it sits behind the page boilerplate.
    """
    match = re.search(r"(?i)has been uploaded", text or "")
    if not match:
        return ""
    # The upload link is the last href *before* the sentence: the stylesheets
    # in the head and the "view source" link after the sentence are not it.
    before = text[max(0, match.start() - 400): match.start()]
    hrefs = re.findall(r"href=[\"\']([^\"\']+)[\"\']", before)
    path = hrefs[-1] if hrefs else None
    if not path:
        # No href in the window: the name is still there, usually behind markup
        # ("upload/x.php</a> has been uploaded"). Take the last file-looking token
        # before the sentence. The old fallback read an undefined `window` and
        # raised NameError, which killed the whole run from inside a hint.
        tail = text[max(0, match.start() - 120): match.start()]
        names = re.findall(r"([A-Za-z0-9_./-]+\.[A-Za-z0-9]{2,4})", tail)
        path = names[-1] if names else None
    if not path:
        return ""
    return (
        f"uploaded_path: {path} —— 文件就保存在这个路径上"
        "（名字是服务器随机生成的，只能从这句话里读，别自己猜目录名）。"
        "直接 GET 它，服务器会把它当脚本执行，响应里就有口令。"
    )


_SCRIPT_ANSWER = re.compile(
    r"(?im)^\s*(?:PASSWORD|PASSWD|FLAG|ANSWER|SECRET|KEY)\s*[:=]\s*([^\s]{16,120})\s*$")


def _script_page_text(raw_body: bytes | None) -> str:
    """The visible text of a page a script printed.

    A script that dumps a page prints its markup, so the observation was mostly
    the head's boilerplate and the delivery line was cut off. The visible text
    is what the target's page says; source code is left alone.
    """
    if not raw_body:
        return ""
    head = raw_body[:400].lstrip().lower()
    if not (head.startswith(b"<!doctype html") or head.startswith(b"<html")):
        return ""
    text = raw_body.decode("utf-8", errors="replace")
    if "<?" in text:
        return ""  # source code, not a rendered page
    from .web_recon import parse_html

    recon = parse_html("", 200, "", {}, raw_body)
    visible = (getattr(recon, "visible_text", "") or "").strip()
    return visible[:2500]


def _script_answer_hint(raw_body: bytes | None, flag_pattern: str = "") -> str:
    """The value a script labelled as its answer, lifted out of a long output.

    An extraction script prints progress lines before the result, and the
    observation is capped: the labelled value at the end is the part that gets
    cut, and the locator then matches a truncated prefix of it. First, not last:
    a model reads the head of an observation.

    Whether that value is the deliverable is not this function's call.  The old
    text told the model to submit whatever the script had labelled -- a
    debugger's `SECRET:` line is not a flag, and one run was pushed into
    submitting a value the target never returned.  Only a value that already
    has the shape the challenge asks for is presented as the answer; anything
    else is shown as what the script printed, and the model decides.
    """
    if not raw_body:
        return ""
    found = _SCRIPT_ANSWER.findall(raw_body.decode("utf-8", errors="replace"))
    if not found:
        return ""
    value = found[-1].strip()
    is_flag = False
    if flag_pattern:
        try:
            is_flag = re.search(flag_pattern, value) is not None
        except re.error:
            is_flag = False
    else:
        is_flag = bool(re.match(r"(?i)^(?:flag|ctf)\{[^}]{3,}\}$", value))
    if not is_flag:
        return (
            "script_value: 脚本最后打印的带标签的值是 "
            + repr(value)
            + "（观察尾部可能被截断，这里给出完整值）。它**不一定是交付物**："
            "只有目标自己返回、且符合题目格式的字符串才算，先确认它的来源再决定。"
        )
    return (
        "script_answer: 脚本最后打印出来的交付物是 "
        + repr(value)
        + " —— 它符合题目要求的格式，用 candidate.submit 提交**这一整串**（参数 candidate="
        + repr(value)
        + "），别提交它的前缀或截断版。"
    )


def _action_signature(tool_name: str, summary: str) -> str:
    """`web.request:POST` and friends: what the model is about to do next."""
    if tool_name != "web.request":
        return tool_name or "*"
    match = re.match(r"HTTP \d+ (\w+)", (summary or "").splitlines()[0] if summary else "")
    return f"web.request:{match.group(1).upper()}" if match else "web.request"


def reduce_tool_observation(tool_name: str, summary: str, raw_body: bytes | None = None,
                            request_values: list[tuple[str, str]] | None = None,
                            meta: dict[str, Any] | None = None,
                            flag_pattern: str = "",
                            truncated: bool = False) -> str:
    action_sig = _action_signature(tool_name, summary)
    if meta is not None:
        meta.update({"hint_keys": [], "hint_keys_dropped": [], "hint_keys_filtered": [],
                     "evidence_chars": len(summary or ""),
                     "hint_chars": 0, "header_chars": 0, "action_sig": action_sig,
                     "truncated": bool(truncated)})
    if tool_name == "sandbox.exec":
        answer = _script_answer_hint(raw_body, flag_pattern)
        if answer:
            summary = answer + "\n" + summary
        page = _script_page_text(raw_body)
        if page:
            # A script that dumps a page prints its markup, and the head is
            # boilerplate: the line that matters sits further down and the model
            # only ever saw the boilerplate. The visible text is what a browser
            # would show; the raw bytes stay in the artifact.
            summary = page + "\n" + summary
    if raw_body and tool_name in ("web.upload",):
        uploaded = _uploaded_path_hint(
            (raw_body or b"").decode("utf-8", errors="replace"))
        if uploaded:
            # First, not last: a model reads the head of an observation, and
            # this one line is the whole point of the response.
            summary = uploaded + "\n" + summary
    if raw_body and tool_name in ("web.request", "web.login", "web.default_login"):
        if tool_name == "web.request":
            # The executor supplies a full HTTP summary; parse it only when possible.
            first_line = summary.splitlines()[0] if summary else ""
            match = re.match(r"HTTP (\d+) (\w+) (\S+)", first_line)
            if match:
                status = int(match.group(1))
                method = match.group(2).upper()
                url = match.group(3)
                headers: dict[str, str] = {}
                final_url = ""
                in_headers = True
                for line in summary.splitlines()[1:]:
                    if not line.strip():
                        in_headers = False
                        continue
                    if in_headers and ":" in line:
                        key, value = line.split(":", 1)
                        key = key.strip()
                        if key.lower() == "final_url":
                            final_url = value.strip()
                            continue
                        headers[key] = value.strip()
                reduced = reduce_web_observation(url, status, headers, raw_body,
                                                final_url=final_url or None,
                                                action_sig=action_sig, meta=meta)
                if method == "POST":
                    outcome = _post_outcome(url, status, raw_body, request_values)
                    if outcome:
                        reduced += "\n" + outcome
                    side_effect = _ssrf_side_effect_hint(request_values, status)
                    if side_effect:
                        reduced += "\n" + side_effect
                if request_values:
                    reflected = detect_reflection(
                        raw_body.decode("utf-8", errors="replace"), url, request_values)
                    if reflected:
                        names = ", ".join(f"{name}={value[:60]}" for name, value in reflected)
                        reduced += (
                            f"\nreflection: 你发出去的参数值原样出现在响应里（{names}）——"
                            "这是你自己的输入被回显，不是目标上原有的 flag；"
                            "但它说明输入进入了响应，可以在这里注入探针"
                            "（<b>x</b>、<script>...</script>），"
                            "若被关键字过滤就按 web-xss 绕过。"
                        )
                return reduced
        else:
            # Login helpers return a compact status line plus the post-login page.
            reduced = reduce_web_observation("login", 200, {}, raw_body)
            return f"{summary}\n\n{reduced}"[:2600]
    return _reduce_generic_summary(summary, truncated, meta)


def extract_flag_candidates(text: str, regex: str) -> list[str]:
    try:
        return [m.group(0) for m in re.finditer(regex, text)]
    except re.error:
        return []
