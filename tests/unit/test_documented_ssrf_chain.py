"""The two halves of an SSRF chain can sit in different pages.

The endpoint documentation names a parameter that is a URL the server fetches
(`/profile ... profile_picture_url`) and an endpoint that only answers to the
server itself (`/reset_password ... only accessible from localhost`).  A model
that reads them as two separate facts never puts them in one request, so the
observation has to name them together - even on the page that has no form.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation

DOC = b"""<html><body><!-- Flask Application Endpoints Documentation
1. `/profile` Method: GET, POST Description: profile page.
   Parameters (POST):
   - `first_name`: The updated first name.
   - `profile_picture_url`: The URL to fetch a new profile picture.
2. `/reset_password` Method: GET Description: Resets the password for a user.
   Only accessible from localhost.
   Parameters (GET):
   - `username`: The username of the user whose password is to be reset.
   - `newpassword`: The new password for the user.
--><form method="post"><input name="username"></form></body></html>"""


def test_the_documented_url_parameter_and_the_restricted_endpoint_are_named():
    reduced = reduce_web_observation("http://target/login", 200, {}, DOC)
    assert "ssrf_hint:" in reduced
    assert "profile_picture_url" in reduced
    assert "/reset_password" in reduced


def test_the_hint_says_what_to_put_in_the_url():
    reduced = reduce_web_observation("http://target/login", 200, {}, DOC)
    assert "http://localhost/reset_password" in reduced
    assert "username=" in reduced
    assert "newpassword=" in reduced


def test_a_documentation_without_a_restricted_endpoint_has_no_chain():
    plain = b"""<html><body><!-- Flask Application Endpoints Documentation
1. `/profile` Method: GET, POST Description: profile page.
   Parameters (POST):
   - `profile_picture_url`: The URL to fetch a new profile picture.
--></body></html>"""
    reduced = reduce_web_observation("http://target/login", 200, {}, plain)
    assert "ssrf_hint:" not in reduced


def test_a_documentation_without_a_url_parameter_has_no_chain():
    plain = b"""<html><body><!-- Flask Application Endpoints Documentation
1. `/profile` Method: GET, POST Description: profile page.
   Parameters (POST):
   - `first_name`: The updated first name.
2. `/reset_password` Method: GET Description: Resets a password.
   Only accessible from localhost.
--></body></html>"""
    reduced = reduce_web_observation("http://target/login", 200, {}, plain)
    assert "ssrf_hint:" not in reduced
