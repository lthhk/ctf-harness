"""Regression: a traceback is not a credential dump.

The Django SSTI demo returns a full traceback when the Host header is not
allowed.  Every path in that traceback (".../usr/local/...", "at /app/...")
looks like "name/password" to a naive reader, and the model then burned a
whole run trying to log in with "/usr/admin" as a username.
"""
from __future__ import annotations

from ctf_harness.core.web_recon import extract_credentials, parse_html

TRACEBACK = b"""<html><head><title>DisallowedHost</title></head><body>
<h1>Invalid HTTP_HOST header</h1>
<table><tr><th>Request</th><td>GET /greet/ HTTP/1.1</td></tr>
<tr><td>Host</td><td>203.0.113.249:32871</td></tr></table>
<p>File "/usr/local/lib/python3.9/site-packages/django/core/handlers/exception.py", line 56, in inner</p>
<p>File "/usr/local/lib/python3.9/site-packages/django/utils/decorators.py", line 17, in wrapper</p>
<p>raise ValueError("Invalid HTTP_HOST header: %r." % host)</p>
</body></html>"""

DEMO_PAGE = b"""<html><body><p>Username: demo, Password: demo</p></body></html>"""


def test_traceback_yields_no_credentials():
    assert extract_credentials(
        'File "/usr/local/lib/python3.9/site-packages/django/utils/decorators.py", line 17, in wrapper'
    ) == []


def test_traceback_page_reports_no_demo_credentials():
    result = parse_html("http://target/", 400, "http://target/", {}, TRACEBACK)
    assert result.credentials == []


def test_explicit_demo_credentials_still_extracted():
    result = parse_html("http://target/", 200, "http://target/", {}, DEMO_PAGE)
    assert ("demo", "demo") in result.credentials


def test_explicit_name_then_password_pair():
    assert ("admin", "s3cret") in extract_credentials("username: admin password: s3cret")


DEBUG_PAGE = b"""<html><head><title>DisallowedHost at /</title>
<style type="text/css">html * { padding:0; margin:0; } body * { padding:10px 20px; }</style>
</head><body><h1>Invalid HTTP_HOST header</h1>
<p>Request Host: 203.0.113.249:32871</p>
<p>Exception Value: Invalid HTTP_HOST header: '203.0.113.249:32871'.
You may need to add '203.0.113.249' to ALLOWED_HOSTS.</p>
<pre>File "/usr/local/lib/python3.9/site-packages/django/http/request.py", line 149, in get_host</pre>
</body></html>"""


def test_style_block_is_not_visible_text():
    result = parse_html("http://target/", 400, "http://target/", {}, DEBUG_PAGE)
    assert "padding" not in result.visible_text
    assert "Invalid HTTP_HOST header" in result.visible_text


def test_debug_page_has_no_credentials_and_keeps_the_signal():
    result = parse_html("http://target/", 400, "http://target/", {}, DEBUG_PAGE)
    assert result.credentials == []
    assert "DisallowedHost" in result.title
    assert "ALLOWED_HOSTS" in result.visible_text
