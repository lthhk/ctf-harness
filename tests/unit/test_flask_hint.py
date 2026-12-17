"""A Flask banner names three ways in, none of them the login form.

The debugger leaks the source, the session cookie is signed with a key that
is often a tutorial default, and XML endpoints are usually parsed with
external entities on.  The observation has to name all three.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation


def test_a_flask_server_is_pointed_at_the_two_weaknesses():
    """The hint names the weakness and where the recipe lives.

    The recipe itself belongs in the knowledge base: a hint that carries the
    payload turns the range into a script the model reads out.
    """
    reduced = reduce_web_observation("http://target/", 200,
                                     {"Server": "Werkzeug/3.0.6 Python/3.8.20"},
                                     b"<html><body>hi</body></html>")
    assert "flask_hint:" in reduced
    assert "traceback" in reduced
    assert "Flask 会话伪造" in reduced
    assert "your_secret_key" not in reduced


def test_another_server_gets_no_flask_hint():
    reduced = reduce_web_observation("http://target/", 200, {"Server": "nginx/1.25"},
                                     b"<html><body>hi</body></html>")
    assert "flask_hint:" not in reduced


def test_a_flask_app_behind_a_proxy_is_still_recognised():
    """The banner is hidden; the session cookie is not.

    A Flask app behind Apache answers `Server: Apache/2.4.x`, so the hint never
    fired and two runs on a proxied Flask login never looked up the document
    that solves it.
    """
    reduced = reduce_web_observation(
        "http://target/login", 200,
        {"Server": "Apache/2.4.67 (Debian)",
         "Set-Cookie": "session=eyJ1c2VyIjoiYWRtaW4ifQ.Zx1y2A.8f3c1a0b9d2e4f6a7b8c9d0e"},
        b"<html><body>hi</body></html>")
    assert "flask_hint:" in reduced
    assert "Flask 会话伪造" in reduced


def test_a_plain_cookie_does_not_trigger_the_flask_hint():
    reduced = reduce_web_observation(
        "http://target/", 200,
        {"Server": "Apache/2.4.67 (Debian)", "Set-Cookie": "PHPSESSID=6f3c1a0b9d2e4f6a"},
        b"<html><body>hi</body></html>")
    assert "flask_hint:" not in reduced


def test_a_werkzeug_debugger_page_is_recognised_without_a_banner():
    reduced = reduce_web_observation(
        "http://target/", 500, {},
        b"<html><body><h1>werkzeug.exceptions.BadRequestKeyError</h1></body></html>")
    assert "flask_hint:" in reduced
