"""A URL field is an SSRF entry, and the observation has to say so.

The profile form had a "profile_picture_url" field, and the application
documented a password reset that only works from localhost.  The two facts
together are the challenge, and the model has to see both.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

FORM = b"""<html><body><form method="post" enctype="multipart/form-data">
<input name="first_name" value="H"><input name="email" type="email" value="a@b.c">
<input name="profile_picture" type="file">
<input name="profile_picture_url" type="url">
</form></body></html>"""


def test_the_url_field_is_called_out():
    reduced = reduce_web_observation("http://target/profile", 200, {}, FORM)
    assert "url_field:" in reduced
    assert "profile_picture_url" in reduced
    assert "SSRF" in reduced


def test_a_form_without_a_url_field_says_nothing():
    plain = b"""<html><body><form><input name="username"><input name="password" type="password"></form></body></html>"""
    reduced = reduce_web_observation("http://target/login", 200, {}, plain)
    assert "url_field:" not in reduced
