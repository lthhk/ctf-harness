"""Deterministic Web reconnaissance for authorized black-box tasks."""
from __future__ import annotations

import html
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser


@dataclass
class WebInput:
    name: str
    type: str = "text"
    value: str = ""


@dataclass
class WebForm:
    action: str
    method: str = "GET"
    inputs: list[WebInput] = field(default_factory=list)
    # The values a select offers: the first thing worth probing on a filter.
    options: list[tuple[str, list[str]]] = field(default_factory=list)

    def input_names(self) -> list[str]:
        return [item.name for item in self.inputs if item.name]


@dataclass
class WebReconResult:
    url: str
    final_url: str
    status: int
    headers: dict[str, str]
    body: bytes
    title: str = ""
    forms: list[WebForm] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    # The images the page shows. A fetched-and-stored file appears here, and
    # its path is the way back to what the server saw.
    images: list[str] = field(default_factory=list)
    # Inline scripts: the API endpoint and its query often live here.
    inline_scripts: list[str] = field(default_factory=list)
    # The assets the page loads. Their URLs often name the endpoints the page
    # talks to - a file service with a filename parameter, for instance.
    assets: list[str] = field(default_factory=list)
    comments: list[str] = field(default_factory=list)
    visible_text: str = ""
    # The length of the whole visible text, not of the truncated copy: two long
    # pages can share their first characters and still be different pages.
    visible_length: int = 0
    credentials: list[tuple[str, str]] = field(default_factory=list)
    # Every select on the page, even one that is not inside a form.
    selects: list[tuple[str, list[str]]] = field(default_factory=list)
    error: str = ""

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = ""
        self._in_title = False
        self.forms: list[WebForm] = []
        self.current: WebForm | None = None
        self.links: list[str] = []
        self.images: list[str] = []
        self.inline_scripts: list[str] = []
        self.assets: list[str] = []
        self.comments: list[str] = []
        self.text_parts: list[str] = []
        self.selects: list[tuple[str, list[str]]] = []
        self._select_name: str | None = None
        self._select_values: list[str] = []
        # The text of a <style> or <script> block is code, not content. A
        # framework error page inlines a whole stylesheet, and the CSS would
        # otherwise be the first thing the model reads.
        self._skip_depth = 0
        # The parts of an inline script: the API endpoint and the query it
        # sends are usually written there.
        self._script_parts: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag in ("style", "script"):
            # The content of the block is code, but the tag itself still names
            # a file the application serves.
            asset = values.get("href") or values.get("src")
            if asset:
                self.assets.append(asset)
            if tag == "script" and not asset:
                self._script_parts = []
            self._skip_depth += 1
            return
        if tag == "title":
            self._in_title = True
        elif tag == "form":
            self.current = WebForm(
                action=values.get("action", ""),
                method=values.get("method", "GET").upper(),
            )
        elif tag == "input" and self.current is not None:
            self.current.inputs.append(
                WebInput(
                    name=values.get("name", ""),
                    type=values.get("type", "text").lower(),
                    value=values.get("value", ""),
                )
            )
        elif tag == "textarea":
            # A text area is a form field like any other; without it the
            # model never learns that the form has a message body.
            if self.current is not None and values.get("name"):
                self.current.inputs.append(
                    WebInput(
                        name=values.get("name", ""),
                        type="textarea",
                        value=values.get("value", ""),
                    )
                )
        elif tag == "select":
            self._select_name = values.get("name") or values.get("id") or ""
            self._select_values = []
        elif tag == "option" and self._select_name is not None:
            self._select_values.append(values.get("value", ""))
        elif tag == "a" and values.get("href"):
            self.links.append(values["href"])
        elif tag in ("link", "iframe", "embed", "object"):
            # The asset URL is a lead: "/resource?filename=..." says the app
            # serves files by name.
            asset = values.get("href") or values.get("src") or values.get("data")
            if asset:
                self.assets.append(asset)
        elif tag == "img" and values.get("src"):
            self.assets.append(values["src"])
            self.images.append(values["src"])

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self._skip_depth = max(0, self._skip_depth - 1)
            if tag == "script" and self._script_parts is not None:
                text = " ".join(self._script_parts).strip()
                if text:
                    self.inline_scripts.append(text)
                self._script_parts = None
            return
        if tag == "title":
            self._in_title = False
        elif tag == "form" and self.current is not None:
            self.forms.append(self.current)
            self.current = None
        elif tag == "select" and self._select_name is not None:
            entry = (self._select_name, list(self._select_values))
            if self.current is not None:
                self.current.options.append(entry)
            self.selects.append(entry)
            self._select_name = None
            self._select_values = []

    def handle_data(self, data):
        if self._skip_depth:
            if self._script_parts is not None and data.strip():
                self._script_parts.append(data.strip())
            return
        if self._in_title:
            self.title += data
        if data.strip():
            self.text_parts.append(data.strip())

    def handle_comment(self, data):
        if data.strip():
            self.comments.append(data.strip())


def normalize_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            urllib.parse.quote(parsed.path, safe="/%"),
            urllib.parse.quote(parsed.query, safe="=&%+"),
            urllib.parse.quote(parsed.fragment, safe=""),
        )
    )


def fetch_url(url: str, timeout: int = 10, *, method: str = "GET",
              data: bytes | None = None,
              content_type: str | None = None) -> tuple[int, str, dict[str, str], bytes]:
    headers = {"User-Agent": "ctf-harness-recon/0.2"}
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(
        normalize_url(url),
        data=data,
        headers=headers,
        method=method.upper(),
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(500_000)
            return response.getcode(), response.geturl(), dict(response.headers.items()), body
    except urllib.error.HTTPError as exc:
        body = exc.read(500_000)
        return exc.code, exc.geturl(), dict(exc.headers.items()) if exc.headers else {}, body


def parse_html(url: str, status: int, final_url: str, headers: dict[str, str], body: bytes) -> WebReconResult:
    text = body.decode("utf-8", errors="replace")
    parser = _Parser()
    try:
        parser.feed(text)
    except Exception:  # noqa: BLE001 - malformed HTML is still useful
        pass
    visible = html.unescape(re.sub(r"\s+", " ", " ".join(parser.text_parts))).strip()
    credentials = extract_credentials(visible)
    return WebReconResult(
        url=url,
        final_url=final_url,
        status=status,
        headers=headers,
        body=body,
        title=html.unescape(parser.title).strip(),
        forms=parser.forms,
        links=list(dict.fromkeys(parser.links))[:50],
        images=list(dict.fromkeys(parser.images))[:20],
        inline_scripts=list(dict.fromkeys(parser.inline_scripts))[:3],
        assets=list(dict.fromkeys(parser.assets))[:40],
        comments=parser.comments[:20],
        visible_text=visible[:4000],
        visible_length=len(visible),
        credentials=credentials,
        selects=list(parser.selects),
    )


def recon_url(url: str, timeout: int = 10) -> WebReconResult:
    try:
        status, final_url, headers, body = fetch_url(url, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - caller handles empty/error recon
        return WebReconResult(
            url=url,
            final_url=url,
            status=0,
            headers={},
            body=b"",
            error=f"{type(exc).__name__}: {exc}",
        )
    return parse_html(url, status, final_url, headers, body)


#: A version number is not a password, and a server banner is not an account.
_VERSION_RE = re.compile(r"\d+(?:\.\d+)+")
_SERVER_NAMES = frozenset({"apache", "nginx", "iis", "server", "http", "https",
                           "python", "php", "java", "tomcat", "jetty", "gunicorn"})


def extract_credentials(text: str) -> list[tuple[str, str]]:
    """Extract explicitly displayed demo credentials, never guessed secrets.

    A traceback is full of paths, and "at /usr/local/..." looks exactly like a
    name and a password to a careless reader. Only an explicit
    name-then-password statement counts, and the "demo/demo" shape only counts
    next to a credential word.
    """
    pairs: list[tuple[str, str]] = []

    explicit = re.compile(
        r"(?i)(?:username|user|账号|用户名)\s*[:：=]\s*([^,;\s，；]+)\s*[,，;；]?\s*"
        r"(?:password|pass|密码|口令)\s*[:：=]\s*([^\s,;，；<]+)"
    )
    for match in explicit.finditer(text):
        username, password = match.group(1).strip(), match.group(2).strip()
        # A traceback shows code, not credentials: "username = request.form['x']"
        # is an assignment, and reading it as a login is a dead end.
        if any(ch in username + password for ch in "[]{}()'"):
            continue
        if username and password and "/" not in password and (username, password) not in pairs:
            pairs.append((username, password))

    if not pairs:
        # The "demo/demo" shape only counts when a credential word sits close
        # in front of it. A traceback is full of "at /usr/local/..." and
        # "text/html"; those are paths, not accounts.
        slash = re.compile(r"(?i)\b([A-Za-z0-9_.-]{2,32})\s*/\s*([A-Za-z0-9_.!@#$%^&*+-]{2,64})\b")
        # The keyword must name the credential, not merely contain a word that
        # looks like one: "accounts/list" in a path is not an account.
        keyword = re.compile(
            r"(?i)(username|user\s*name|password|pass\s*word|账号|用户名|密码|口令|"
            r"凭据|凭据|登录|用户名|demo\s*[:/]|credentials)"
        )
        for match in slash.finditer(text):
            window = text[max(0, match.start() - 40):match.start()]
            if not keyword.search(window):
                continue
            username, password = match.group(1).strip(), match.group(2).strip()
            if not username or not password:
                continue
            # "credentials ... Apache/2.4.66 (Ubuntu) Server at ..." is a server
            # banner, not an account: the keyword sits next to it by accident.
            if _VERSION_RE.fullmatch(password) or username.lower() in _SERVER_NAMES:
                continue
            if (username, password) not in pairs:
                pairs.append((username, password))
    return pairs[:5]


def render_recon_facts(result: WebReconResult) -> list[str]:
    facts = [
        f"入口 {result.url} -> HTTP {result.status}, final={result.final_url}, title={result.title or '(none)'}, bytes={len(result.body)}"
    ]
    for form in result.forms:
        fields = ", ".join(
            f"name={item.name} type={item.type}" for item in form.inputs if item.name
        )
        facts.append(f"HTML 表单: {form.method} {form.action or result.url}，字段 [{fields}]")
    if result.links:
        facts.append("页面链接: " + ", ".join(result.links[:15]))
    if result.images:
        facts.append("页面图片: " + ", ".join(result.images[:10]))
    if result.assets:
        page_host = urllib.parse.urlsplit(result.url or "").netloc.lower()
        endpoints = []
        for item in result.assets:
            if "?" not in item:
                continue
            host = urllib.parse.urlsplit(item).netloc.lower()
            if host and host != page_host:
                continue
            endpoints.append(item)
        plain = [item for item in result.assets if item not in endpoints]
        if endpoints:
            facts.append("带参数的静态资源（可能是取文件的端点）: " + ", ".join(endpoints[:10]))
        if plain:
            facts.append("页面静态资源: " + ", ".join(plain[:10]))
    if result.comments:
        facts.append("HTML 注释: " + " | ".join(result.comments[:5]))
    if result.credentials:
        rendered = ", ".join(f"{u}/<password-hidden>" for u, _ in result.credentials)
        facts.append(f"页面可见演示凭据: {rendered}")
    for name, values in result.selects[:8]:
        offered = ", ".join(v for v in values if v)
        if offered:
            # The values a filter offers: the cheapest first probe is to try
            # each of them and compare what comes back.
            facts.append(f"页面枚举取值: {name}=[{offered}]")
    if result.visible_text:
        facts.append("页面可见文本: " + result.visible_text[:700])
    return facts
