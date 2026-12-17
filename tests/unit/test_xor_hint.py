"""The cookie is XOR encrypted and the key is censored: known plaintext wins.

The source states the default value that was encrypted, so the key can be
recovered by XOR-ing the known plaintext with the ciphertext - and the
cookie the target just set is not repeated in the body.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation


def test_the_set_cookie_is_shown():
    reduced = reduce_web_observation(
        "http://target/", 200,
        {"Set-Cookie": "data=EGAgHwQ1IxYY%3D", "Content-Type": "text/html"},
        b"<html>Cookies are protected with XOR encryption</html>")
    assert "set_cookie:" in reduced
    assert "EGAgHwQ1IxYY" in reduced


def test_the_xor_shortcut_is_named():
    reduced = reduce_web_observation(
        "http://target/", 200,
        {"Set-Cookie": "data=EGAgHwQ1IxYY%3D", "Content-Type": "text/html"},
        b"<html>Cookies are protected with XOR encryption</html>")
    assert "xor_hint:" in reduced
    assert "已知明文" in reduced


def test_a_page_without_a_cookie_has_no_xor_hint():
    reduced = reduce_web_observation(
        "http://target/", 200, {"Content-Type": "text/html"},
        b"<html>Cookies are protected with XOR encryption</html>")
    assert "xor_hint:" not in reduced
