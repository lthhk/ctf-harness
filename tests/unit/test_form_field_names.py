"""The parameter name has to be readable as a parameter name.

"fields=[name:text]" reads like a label and a value, so a small model sent
the *type* as the query parameter and never hit the input at all.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation
from ctf_harness.core.web_recon import parse_html, render_recon_facts

HTML = b"""<html><body><form class="box-form">
<input type=text name=name placeholder="Enter your name..." >
</form></body></html>"""


def test_the_field_line_names_the_parameter_and_its_type():
    reduced = reduce_web_observation("http://target/page", 200, {}, HTML)
    assert "fields=[name=name type=text]" in reduced
    assert "name:text" not in reduced


def test_the_hint_says_where_the_field_goes():
    reduced = reduce_web_observation("http://target/page", 200, {}, HTML)
    assert "form_hint:" in reduced
    assert "params" in reduced


def test_the_recon_facts_use_the_same_format():
    result = parse_html("http://target/page", 200, "http://target/page", {}, HTML)
    facts = render_recon_facts(result)
    assert any("name=name type=text" in fact for fact in facts)
