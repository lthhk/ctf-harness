"""Two answers the response itself gives are worth naming.

The database complained about the syntax, and the target said the record is
for admins only.  Both are branches to work on, not dead ends.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation


def test_a_sql_error_names_the_injection_shape():
    body = b'{"errors": [{"message": "sqlite3.OperationalError: unterminated string"}]}'
    reduced = reduce_web_observation("http://target/graphql/", 200, {}, body)
    assert "sql_hint:" in reduced
    assert "OR" in reduced


def test_an_admin_only_record_is_a_branch():
    body = b'{"errors": [{"message": "Only admins can see private jobs"}]}'
    reduced = reduce_web_observation("http://target/graphql/", 200, {}, body)
    assert "authz_hint:" in reduced


def test_a_plain_response_has_neither_hint():
    reduced = reduce_web_observation("http://target/", 200, {}, b"<html>ok</html>")
    assert "sql_hint:" not in reduced
    assert "authz_hint:" not in reduced


def test_a_graphql_syntax_error_names_the_unbalanced_braces():
    body = (b'{"data": null, "errors": [{"message": "Syntax Error: Expected Name, '
            b'found <EOF>.", "locations": [{"line": 1, "column": 74}]}]}')
    reduced = reduce_web_observation("http://target/graphql/", 200, {}, body)
    assert "graphql_hint:" in reduced
    assert "}" in reduced
