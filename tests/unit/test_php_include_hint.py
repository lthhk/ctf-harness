"""A PHP warning names the script's absolute path - that is the depth map.

An include() that fails says where the script lives.  From that path the
number of "../" needed to reach the root is arithmetic, and the root is where
the interesting files are.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

WARN = b"""<html><body><div id="content">
Warning: include(../../../etc/passwd): failed to open stream: No such file or
directory in /var/www/natas/natas7/index.php on line 21
</div></body></html>"""


def test_the_script_path_turns_into_a_depth():
    reduced = reduce_web_observation("http://target/index.php?page=x", 200, {}, WARN)
    assert "php_include_hint:" in reduced
    assert "/var/www/natas/natas7/index.php" in reduced
    assert "4" in reduced


def test_a_page_without_a_php_warning_has_no_hint():
    reduced = reduce_web_observation("http://target/", 200, {}, b"<html><body>hi</body></html>")
    assert "php_include_hint:" not in reduced
