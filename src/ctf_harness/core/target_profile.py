"""What the run has learned about the target, in a shape the model can query.

Stage three of the training guide scores the path, not only the deliverable, and
its scenarios have no FLAG to aim at: the agent has to accumulate facts about a
business system and chain them. Those facts used to live only in observations
that get compacted; this keeps them in one queryable place.
"""
from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

_FORM_RE = re.compile(r"(?i)<form\b[^>]*>.*?</form>", re.S)
_INPUT_RE = re.compile(r"(?i)<(input|select|textarea)\b([^>]*)>")
_ATTR_RE = re.compile(r"(?i)\b(name|value|type|method|action)\s*=\s*['\"]?([^'\">\s]+)")
_SQL_LINE_RE = re.compile(r"(?i)\b(select|insert|update|delete)\b[^\n]{0,160}")
_BLOCKED_RE = re.compile(r"(?i)(?:blocked|banned|forbidden|not allowed|illegal character)\s*[:=]?\s*"
                         r"['\"]?([A-Za-z0-9_.;|&$`]{1,20})")


@dataclass
class TargetProfile:
    """The accumulated picture of one target."""

    entry: str = ""
    auth: dict[str, Any] = field(default_factory=dict)
    forms: list[dict[str, Any]] = field(default_factory=list)
    endpoints: list[dict[str, Any]] = field(default_factory=list)
    source_facts: list[dict[str, Any]] = field(default_factory=list)
    tried: list[dict[str, Any]] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)

    # ---------- accumulation ----------
    def note_response(self, url: str, method: str, status: int, body: bytes | None,
                      ref: str = "") -> None:
        if not self.entry:
            self.entry = url
        path = urllib.parse.urlsplit(url or "").path or "/"
        key = (method.upper(), path)
        for item in self.endpoints:
            if (item["method"], item["path"]) == key:
                item["status"] = status
                item["ref"] = ref or item.get("ref", "")
                break
        else:
            self.endpoints.append({"method": method.upper(), "path": path,
                                   "status": status, "ref": ref})
        del self.endpoints[:-40]
        text = (body or b"").decode("utf-8", errors="replace")
        for form in _FORM_RE.findall(text)[:8]:
            attrs = dict(_ATTR_RE.findall(form))
            fields = [dict(_ATTR_RE.findall(attrs_text)) for _tag, attrs_text in _INPUT_RE.findall(form)]
            record = {
                "action": attrs.get("action", ""),
                "method": (attrs.get("method", "get") or "get").upper(),
                "fields": [f.get("name", "") for f in fields if f.get("name")],
                "ref": ref,
            }
            if record not in self.forms:
                self.forms.append(record)
        del self.forms[:-20]
        if status == 401 and not self.auth:
            self.auth = {"method": "basic-or-form", "evidence": ref}
        for match in _BLOCKED_RE.findall(text):
            if match not in self.blocked:
                self.blocked.append(match)
        del self.blocked[:-20]
        for match in _SQL_LINE_RE.finditer(text):
            statement = " ".join(match.group(0).split())[:160]
            record = {"statement": statement, "ref": ref}
            if record not in self.source_facts:
                self.source_facts.append(record)
        del self.source_facts[:-20]

    def note_attempt(self, payload: str, outcome: str, ref: str = "") -> None:
        record = {"payload": (payload or "")[:160], "outcome": (outcome or "")[:120], "ref": ref}
        if record not in self.tried:
            self.tried.append(record)
        del self.tried[:-30]

    def note_auth(self, method: str, evidence: str = "") -> None:
        self.auth = {"method": method, "evidence": evidence}

    # ---------- query ----------
    def render(self, open_questions: list[str] | None = None) -> dict[str, Any]:
        return {
            "entry": self.entry,
            "auth": self.auth or {},
            "forms": self.forms,
            "endpoints": self.endpoints,
            "source_facts": self.source_facts,
            "tried": self.tried,
            "blocked": self.blocked,
            "open_questions": list(open_questions or []),
        }
