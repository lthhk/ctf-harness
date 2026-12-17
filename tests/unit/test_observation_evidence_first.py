"""Evidence first, hints second, and only hints that bear on the next action.

A source page used to arrive as six hints and a 250-character slice of the
response, so the lines that decide the level (`mysqli_query`, a commented-out
`echo`) were the ones removed. The budget now belongs to the evidence, and a
hint has to earn its place.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import (
    EVIDENCE_FLOOR, MAX_HINTS, reduce_tool_observation, reduce_web_observation)

SOURCE = b"""<html><body><code>&lt;?php
$query = "SELECT * from users where username=\\"".$_REQUEST["username"]."\\"";
$res = mysqli_query($link, $query);
if($res) {
  if(mysqli_num_rows($res) &gt; 0) {
    //echo "This user exists.&lt;br&gt;";
  } else {
    //echo "This user doesn't exist.&lt;br&gt;";
  }
}
?&gt;</code></body></html>"""


def _reduce(body: bytes, action_sig: str = "web.request:POST", **kw):
    meta: dict = {}
    out = reduce_web_observation("http://target/index-source.html", 200, {}, body,
                                 action_sig=action_sig, meta=meta, **kw)
    return out, meta


def test_the_decisive_source_lines_survive_the_budget():
    out, _meta = _reduce(SOURCE)
    for line in ("mysqli_query", "mysqli_num_rows", "//echo"):
        assert line in out, f"{line} was cut from the observation"


def test_a_long_page_keeps_the_evidence_floor():
    # The floor is a budget, not a length: a page longer than the observation
    # still gets its share of evidence instead of losing it to the hints.
    body = SOURCE + b"<p>filler</p>" * 400
    _out, meta = _reduce(body)
    assert meta["evidence_chars"] >= int(1400 * EVIDENCE_FLOOR) - 1


def test_at_most_two_hints_and_the_rest_are_named():
    body = SOURCE + b'<form method="post"><input name="username"></form>'
    out, meta = _reduce(body)
    assert len(meta["hint_keys"]) <= MAX_HINTS
    assert meta["hint_keys_dropped"], "a dropped hint must still be discoverable"
    assert "more_hints:" in out


def test_a_hint_that_does_not_bear_on_the_action_is_not_shown():
    _out, meta = _reduce(SOURCE, action_sig="web.upload")
    assert "sql_quote_hint" not in meta["hint_keys"]
    assert "sql_quote_hint" in meta["hint_keys_filtered"]


def test_an_unknown_action_keeps_every_hint_candidate():
    _out, meta = _reduce(SOURCE, action_sig="*")
    # Nothing is filtered on relevance, only capped.
    assert len(meta["hint_keys"]) == MAX_HINTS


def test_a_named_driver_is_not_a_database_error():
    out, _meta = _reduce(SOURCE)
    assert "sql_hint:" not in out, "a source page naming mysqli is not a SQL error"


def test_a_real_database_error_still_gets_the_hint():
    body = b'{"errors": [{"message": "sqlite3.OperationalError: unterminated string"}]}'
    out, _meta = _reduce(body)
    assert "sql_hint:" in out


def test_the_programs_own_query_is_not_an_input_to_send_back():
    body = b'<?php $query = "SELECT * from users where username=\\"x\\""; ?>'
    out, _meta = _reduce(body)
    assert "assignment_hint:" not in out


def test_a_compared_secret_is_still_an_input_to_send_back():
    body = b'<? $secret = "FOEIUWGHFEEUHOFUOIU"; ?>'
    out, _meta = _reduce(body)
    assert "assignment_hint:" in out


def test_the_action_signature_is_derived_from_the_request():
    meta: dict = {}
    reduce_tool_observation("web.request", "HTTP 200 POST http://target/x\n\n<html></html>",
                            b"<html></html>", meta=meta)
    assert meta["action_sig"] == "web.request:POST"


def test_metadata_is_reported_for_chain_tracing():
    _out, meta = _reduce(SOURCE)
    for key in ("hint_keys", "hint_keys_dropped", "hint_keys_filtered", "evidence_chars",
                "hint_chars", "header_chars", "action_sig"):
        assert key in meta
