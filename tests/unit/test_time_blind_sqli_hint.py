"""Which kind of blind injection the source announces.

natas17 comments out both echo lines, so the response body never changes and a
script that searches for "This user exists" can only ever be wrong. The
observation has to say which oracle the level actually offers.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

SILENT = b"""<html><body><code>&lt;?php
$query = "SELECT * from users where username=\\"".$_REQUEST["username"]."\\"";
$res = mysqli_query($link, $query);
if($res) {
  if(mysqli_num_rows($res) &gt; 0) {
    //echo "This user exists.&lt;br&gt;";
  } else {
    //echo "This user doesn't exist.&lt;br&gt;";
  }
}
?&gt;</code></body></html>"""

LIVE = b"""<html><body><code>&lt;?php
$query = "SELECT * from users where username='".$_REQUEST["username"]."'";
$res = mysql_query($query);
if(mysql_num_rows($res) &gt; 0) {
  echo "This user exists.&lt;br&gt;";
} else {
  echo "This user doesn't exist.&lt;br&gt;";
}
?&gt;</code></body></html>"""


def test_a_silent_page_gets_the_timing_hint_and_not_the_boolean_one():
    reduced = reduce_web_observation("http://target/index-source.html", 200, {}, SILENT)
    assert "time_blind_sqli_hint:" in reduced
    # "time_blind_sqli_hint:" contains the boolean marker as a substring.
    assert "blind_sqli_hint: 注入点存在" not in reduced
    assert "耗时" in reduced and "SLEEP" in reduced


def test_a_live_echo_page_still_gets_the_boolean_hint():
    reduced = reduce_web_observation("http://target/index-source.html", 200, {}, LIVE)
    assert "blind_sqli_hint:" in reduced
    assert "time_blind_sqli_hint:" not in reduced


def test_an_ordinary_page_gets_neither():
    reduced = reduce_web_observation("http://target/", 200, {}, b"<html><body>hi</body></html>")
    # "time_blind_sqli_hint:" contains the boolean marker as a substring.
    assert "blind_sqli_hint: 注入点存在" not in reduced
    assert "time_blind_sqli_hint:" not in reduced
