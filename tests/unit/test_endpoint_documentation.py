"""The endpoints an application documents in a comment are hard to use.

The comment is prose: a small model reads a wall of text and never connects
"this endpoint is localhost-only" with the field that fetches a URL.  The
observation restates the same facts as a list - nothing new, just readable.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

DOC = b"""<html><body><!-- Flask Application Endpoints Documentation
1. `/` Method: GET Description: Redirects to the profile page if logged in.
2. `/register` Method: GET, POST Description: registration form.
   Parameters (POST):
   - `username`: The desired username.
   - `password`: The desired password.
3. `/profile` Method: GET, POST Description: profile page.
   Parameters (POST):
   - `profile_picture_url`: The URL to fetch a new profile picture.
4. `/reset_password` Method: GET Description: Resets the password for a user.
   Only accessible from localhost.
   Parameters (GET):
   - `username`: The username of the user whose password is to be reset.
   - `newpassword`: The new password for the user.
--></body></html>"""


def test_the_endpoints_are_listed_with_their_parameters():
    reduced = reduce_web_observation("http://target/", 200, {}, DOC)
    assert "endpoints:" in reduced
    assert "/profile GET/POST" in reduced
    assert "profile_picture_url" in reduced
    assert "/reset_password GET" in reduced
    assert "newpassword" in reduced


def test_the_localhost_restriction_is_kept():
    reduced = reduce_web_observation("http://target/", 200, {}, DOC)
    assert "仅限 localhost" in reduced


def test_a_page_without_documentation_has_no_endpoint_line():
    reduced = reduce_web_observation("http://target/", 200, {}, b"<html><body>hi</body></html>")
    assert "endpoints:" not in reduced


FORM_PAGE = b"""<html><body><!-- Flask Application Endpoints Documentation
1. `/profile` Method: GET, POST Description: profile page.
   Parameters (POST):
   - `profile_picture_url`: The URL to fetch a new profile picture.
2. `/reset_password` Method: GET Description: Resets a password.
   Only accessible from localhost.
   Parameters (GET):
   - `username`: The user.
   - `newpassword`: The new password.
--><form method="post"><input name="profile_picture_url" type="url"></form></body></html>"""


def test_a_url_field_and_a_localhost_endpoint_are_named_together():
    reduced = reduce_web_observation("http://target/profile", 200, {}, FORM_PAGE)
    assert "ssrf_hint:" in reduced
    assert "profile_picture_url" in reduced
    assert "/reset_password" in reduced
