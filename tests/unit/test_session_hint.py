"""A level that keeps identity in a PHP session is not a password to guess.

natas18 has a login form and never says "wrong password": the source shows the
session id comes from rand(1, $maxid). Sending the model to the blind-SQLi
playbook is what makes it write the wrong script.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

SESSION = b"""<html><body><code>&lt;?php
$maxid = 640;
function createID($user) { global $maxid; return rand(1, $maxid); }
function my_session_start() {
    if(array_key_exists("PHPSESSID", $_COOKIE) and isValidID($_COOKIE["PHPSESSID"])) {
        session_start();
        $_SESSION["admin"] = 0;
    }
}
?&gt;</code></body></html>"""


def test_a_session_source_is_called_out():
    reduced = reduce_web_observation("http://target/index-source.html", 200, {}, SESSION)
    assert "session_hint:" in reduced
    assert "PHPSESSID" in reduced and "爆破" in reduced


def test_an_ordinary_page_has_no_session_hint():
    reduced = reduce_web_observation("http://target/", 200, {}, b"<html><body>hi</body></html>")
    assert "session_hint:" not in reduced


def test_a_session_level_gets_no_blind_sql_hint():
    reduced = reduce_web_observation("http://target/index-source.html", 200, {}, SESSION)
    assert "blind_sqli_hint:" not in reduced
    assert "time_blind_sqli_hint:" not in reduced


def test_prose_that_names_session_ids_also_counts():
    """natas19 has no source link: its only signal is a sentence.

    "session IDs are no longer sequential" is the level saying what it is, and a
    detector that reads only code tokens sends the model after SQL injection.
    """
    page = b"""<html><body><h1>natas19</h1>
<p>This page uses mostly the same code as the previous level, but session IDs are
no longer sequential...</p>
<form method="post"><input name="username"><input name="password" type="password"></form>
</body></html>"""
    reduced = reduce_web_observation("http://target/", 200, {}, page)
    assert "session_hint:" in reduced
    assert "PHPSESSID" in reduced


def test_an_ordinary_login_page_still_gets_no_session_hint():
    page = b'<html><body><form method="post"><input name="username"></form></body></html>'
    reduced = reduce_web_observation("http://target/", 200, {}, page)
    assert "session_hint:" not in reduced
