"""P0 tests: deterministic Web recon and observation reduction."""
from __future__ import annotations

from ctf_harness.core.web_recon import parse_html, render_recon_facts
from ctf_harness.core.observation_reducer import reduce_web_observation

HTML = b"""<html><head><title>Login</title></head><body>
<p>Username: demo, Password: demo</p>
<form method="post" action="/token">
<input name="username" type="text"><input name="password" type="password">
</form><a href="/docs">docs</a></body></html>"""


def test_parse_forms_credentials_and_links():
    result = parse_html("http://target/", 200, "http://target/", {}, HTML)
    assert result.title == "Login"
    assert result.forms[0].action == "/token"
    assert result.forms[0].input_names() == ["username", "password"]
    assert ("demo", "demo") in result.credentials
    assert "/docs" in result.links
    facts = render_recon_facts(result)
    assert any("HTML 表单" in fact for fact in facts)
    assert any("演示凭据" in fact for fact in facts)


def test_reduce_web_observation_is_bounded():
    text = reduce_web_observation("http://target/", 200, {}, HTML)
    assert "title: Login" in text
    assert "form: POST /token" in text
    assert "visible_credentials" in text
    assert len(text) < 3200
