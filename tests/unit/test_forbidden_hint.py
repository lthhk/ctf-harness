"""A 403 on an endpoint is a different route, not a dead end.

The target answered "forbidden" to a direct request.  When the endpoint only
serves the server itself, the way in is a server-side fetch - the observation
has to say that instead of letting the model try the same URL harder.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation


def test_a_forbidden_response_says_to_change_the_route():
    reduced = reduce_web_observation("http://target/reset_password", 403, {},
                                     b"<html><body>Forbidden</body></html>")
    assert "forbidden_hint:" in reduced
    assert "localhost" in reduced


def test_a_401_is_an_authentication_problem_not_a_route_problem():
    """A 401 says the request carried no credential it accepts.

    Reading it as "this endpoint only serves the server itself" is what sent a
    real run after SSRF and invented cookies on a level that only wanted Basic
    auth, so a 401 must not produce the route hint at all.
    """
    reduced = reduce_web_observation("http://target/admin", 401, {},
                                     b"<html><body>Unauthorized</body></html>")
    assert "forbidden_hint:" not in reduced
    assert "auth_hint:" in reduced
    # The page text must not be read as an authorization branch or a cookie clue.
    assert "authz_hint:" not in reduced
    assert "cookie_hint:" not in reduced


def test_a_successful_response_has_no_forbidden_hint():
    reduced = reduce_web_observation("http://target/", 200, {}, b"<html><body>ok</body></html>")
    assert "forbidden_hint:" not in reduced
