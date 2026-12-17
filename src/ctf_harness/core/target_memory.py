"""What the target told us about itself.

A target often refuses a keyword in one response and states the behaviour it
expects in another: "you can't use 'alert'" here, "you did an alert with
TypeError instead of 'XSS'" there.  The payload has to satisfy both facts at
once, and a model that only sees the current response cannot combine them.

The harness keeps both and puts them together, so the payload hint names the
behaviour, the blocked keyword and the argument the target asked for.
"""
from __future__ import annotations

import re

_BLOCKED_PATTERNS = (
    re.compile(r"(?i)you\s+(?:can'?t|cannot|can\s+not)\s+use[:\s]+['\"‘“]?([^'\"’”\n]{1,40})"),
    re.compile(r"(?i)['\"]([^'\"]{1,40})['\"]\s+is\s+not\s+allowed"),
    re.compile(r"(?i)(?:keyword|word|term|token|character)s?\s+['\"]?([^'\"\n]{1,40})['\"]?\s+"
               r"(?:is|are)\s+(?:blocked|forbidden|banned|not\s+allowed|invalid)"),
    re.compile(r"(?i)(?:blocked|banned|forbidden|not\s+allowed)\s*[:=]\s*['\"]?([^'\"\n]{1,40})"),
)

_BEHAVIOUR_PATTERN = re.compile(
    r"(?i)you\s+did\s+(?:an?\s+)?(?P<action>\w+)\s+with\s+(?P<got>.{0,200}?)\s+instead\s+of\s+"
    r"[\"'‘“](?P<want>[^\"'’\"\n]{1,60})[\"'’\"]",
    re.S,
)


def blocked_keyword(text: str) -> str:
    """The keyword the server refuses, when it says so."""
    for pattern in _BLOCKED_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        keyword = match.group(1).strip().strip("'\"‘’“”")
        if keyword and len(keyword) <= 40 and " " not in keyword:
            return keyword
    return ""


class TargetMemory:
    """The facts a target gave about itself, across the whole run."""

    def __init__(self) -> None:
        self.blocked: str = ""
        self.action: str = ""
        self.argument: str = ""

    def note(self, text: str) -> None:
        if not text:
            return
        if not self.blocked:
            self.blocked = blocked_keyword(text)
        if not self.action:
            match = _BEHAVIOUR_PATTERN.search(text)
            if match:
                self.action = match.group("action")
                self.argument = match.group("want").strip()

    def payload_hint(self) -> str:
        """One payload has to satisfy both facts."""
        if not (self.blocked and self.action and self.argument):
            return ""
        key = self.blocked
        return (
            f"payload_hint: 这个目标要求触发 {self.action}(\"{self.argument}\")，"
            f"而 '{key}' 这个词被它拒绝了。"
            f"所以 payload 要写成一段能执行的脚本："
            f"<script>{self.action}(\"{self.argument}\")</script> 里的 {self.action} 用变形写"
            f"（window['{key[:1]}'+'{key[1:]}'] 形式），"
            f"括号里的参数原样写 \"{self.argument}\"。"
            "括号里写的不是 flag——flag 是触发成功之后页面才给的。"
        )
