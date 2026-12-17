"""What the model has to keep sending.

A header can be the difference between a reachable target and a framework
that refuses the request: Django rejects a host that is not on its
allow-list, a proxy refuses a missing forwarding header, an API needs the
token.  The model finds the right header once and then, a turn later, sends
the next request without it and gets a 400 that looks like a wrong URL.

The working header set is a fact about the target, so the harness keeps it
and hands it back instead of letting the model guess headers again.
"""
from __future__ import annotations

import urllib.parse


class RequestMemory:
    """The request headers that made a host answer, per host."""

    def __init__(self) -> None:
        self._working: dict[str, dict[str, str]] = {}
        self._hinted: set[str] = set()

    @staticmethod
    def _host(url: str) -> str:
        parsed = urllib.parse.urlsplit(url)
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))

    def note(self, url: str, headers: dict[str, str] | None, status: int) -> None:
        """Remember the headers of a request that worked."""
        if not headers or status < 200 or status >= 400:
            return
        host = self._host(url)
        self._working[host] = {**self._working.get(host, {}), **headers}

    def hint(self, url: str, headers: dict[str, str] | None, status: int) -> str:
        """Say what the model left out, when a request that used to work fails."""
        if status < 400:
            return ""
        host = self._host(url)
        working = self._working.get(host)
        if not working:
            return ""
        current = headers or {}
        missing = {key: value for key, value in working.items() if current.get(key) != value}
        if not missing or host in self._hinted:
            return ""
        self._hinted.add(host)
        described = ", ".join(f"{key}: {value}" for key, value in sorted(missing.items()))
        return (
            f"同一个主机 {host} 之前带上请求头 [{described}] 时返回过 2xx，"
            "本次缺少或改动了这些请求头，所以请求被框架拒绝。"
            "请带上同样的请求头再试，不要再改 URL。"
        )

    def render(self) -> list[str]:
        """The working header sets, for the context projection."""
        return [
            f"{host}: " + ", ".join(f"{key}={value}" for key, value in sorted(headers.items()))
            for host, headers in sorted(self._working.items())
        ]
