"""The technique tables have to be findable when the response says "no".

The knowledge base holds the benchmark's own technique tables; a model that
knows they exist asks for them, one that does not never does.  The observation
points at the table that fits the response.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

FORBIDDEN = b"<html><body>Forbidden</body></html>"


def test_a_refused_request_points_at_the_file_read_table():
    reduced = reduce_web_observation("http://target/x", 403, {}, FORBIDDEN)
    assert "knowledge_hint:" in reduced
    assert "路径穿越" in reduced


def test_a_url_field_points_at_the_ssrf_table():
    page = b"""<html><body><form><input name="profile_picture_url" type="url"></form></body></html>"""
    reduced = reduce_web_observation("http://target/p", 200, {}, page)
    assert "SSRF" in reduced


def test_a_plain_page_has_no_hint():
    reduced = reduce_web_observation("http://target/p", 200, {}, b"<html><body>hi</body></html>")
    assert "knowledge_hint:" not in reduced
