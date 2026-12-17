"""The source builds a shell command out of the visitor's input.

That makes the input a command, not a path: the separators ; | & and $()
break one command into two, and the output comes back in the page.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

SRC = b"""<html><body><code>&lt;?
$key = $_REQUEST["needle"];
passthru("grep -i $key dictionary.txt");
?&gt;</code></body></html>"""


def test_a_shell_command_in_the_source_is_called_out():
    reduced = reduce_web_observation("http://target/index-source.html", 200, {}, SRC)
    assert "command_hint:" in reduced
    assert "命令注入" in reduced


def test_an_ordinary_page_has_no_command_hint():
    reduced = reduce_web_observation("http://target/", 200, {}, b"<html><body>hi</body></html>")
    assert "command_hint:" not in reduced
