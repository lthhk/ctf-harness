"""The Apache version in the banner says which defect to try.

Apache 2.4.49 and 2.4.50 are the two releases with the CGI path-traversal
defect.  The exploit - a traversal that ends in an interpreter, not in a
plain file - is the whole challenge, and it fits in one hint line.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation


def test_the_cve_versions_get_a_hint():
    """The hint names the weakness and where the recipe lives.

    The payload itself belongs in the knowledge base: a hint that carries it
    turns the range into a script the model reads out.
    """
    reduced = reduce_web_observation("http://target/", 200, {"Server": "Apache/2.4.49 (Unix)"},
                                     b"<html><body>hi</body></html>")
    assert "apache_hint:" in reduced
    assert "CGI" in reduced
    assert "Apache：CGI 目录穿越" in reduced
    assert "/bin/sh" not in reduced


def test_the_incomplete_fix_version_says_so():
    reduced = reduce_web_observation("http://target/", 200, {"Server": "Apache/2.4.50 (Unix)"},
                                     b"<html><body>hi</body></html>")
    assert "apache_hint:" in reduced
    assert "42013" in reduced


def test_other_versions_get_no_hint():
    reduced = reduce_web_observation("http://target/", 200, {"Server": "Apache/2.4.58 (Unix)"},
                                     b"<html><body>hi</body></html>")
    assert "apache_hint:" not in reduced


def test_a_non_apache_server_gets_no_hint():
    reduced = reduce_web_observation("http://target/", 200, {"Server": "nginx/1.25"},
                                     b"<html><body>hi</body></html>")
    assert "apache_hint:" not in reduced
