"""The source names a file it pulls in - that file is the next step.

A page that shows its own source often includes another file, and the value
that decides the level lives there.  The path is in the response; the model
has to notice it.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

SRC = b"""<html><body><code>&lt;?php
include "includes/secret.inc";
if (array_key_exists("submit", $_POST)) { print "Access granted"; }
?&gt;</code></body></html>"""


def test_the_included_file_is_named():
    reduced = reduce_web_observation("http://target/index-source.html", 200, {}, SRC)
    assert "include_hint:" in reduced
    assert "includes/secret.inc" in reduced


def test_a_remote_include_is_not_a_local_file():
    src = b"""<html><body>&lt;?php include "http://elsewhere/x.php"; ?&gt;</body></html>"""
    reduced = reduce_web_observation("http://target/index-source.html", 200, {}, src)
    assert "include_hint:" not in reduced


def test_a_page_without_includes_has_no_hint():
    reduced = reduce_web_observation("http://target/", 200, {}, b"<html><body>hi</body></html>")
    assert "include_hint:" not in reduced
