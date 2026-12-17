"""The decisive evidence for a reflected injection point.

Every response is 200, so a status code tells the model nothing.  The
evidence is that the value it sent comes back in the page unescaped - and
that also tells it the value is its own, not a flag that was lying around.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import (
    detect_reflection,
    reduce_tool_observation,
)


def _summary(url: str, status: int = 200, body: bytes = b"") -> str:
    return f"HTTP {status} GET {url}\nContent-Type: text/html\n\n" + body.decode("utf-8", "replace")


def test_a_reflected_value_is_found():
    body = b"<html><body><input name=name > MARKER42</body></html>"
    found = detect_reflection(body.decode(), "http://target/page?name=MARKER42",
                              [("name", "MARKER42")])
    assert found == [("name", "MARKER42")]


def test_the_url_echo_is_not_a_reflection():
    """A framework error page echoes the request URL; that is not a reflection."""
    body = b"<html><body>Request URL: http://target/greet/?name=MARKER42</body></html>"
    found = detect_reflection(body.decode(), "http://target/greet/?name=MARKER42",
                              [("name", "MARKER42")])
    assert found == []


def test_an_escaped_value_is_not_a_reflection():
    body = b"<html><body>&lt;script&gt;alert(1)&lt;/script&gt;</body></html>"
    found = detect_reflection(body.decode(), "http://target/page?name=%3Cscript%3E",
                              [("name", "<script>alert(1)</script>")])
    assert found == []


def test_a_short_value_is_ignored():
    body = b"<html><body>a b</body></html>"
    assert detect_reflection(body.decode(), "http://target/?x=a", [("x", "a")]) == []


def test_the_observation_says_the_value_is_the_models_own():
    body = b"<html><body><input name=name > FLAG{test}</body></html>"
    reduced = reduce_tool_observation(
        "web.request",
        _summary("http://target/page?name=FLAG%7Btest%7D", body=body),
        body,
        [("name", "FLAG{test}")],
    )
    assert "reflection:" in reduced
    assert "不是目标上原有的 flag" in reduced
