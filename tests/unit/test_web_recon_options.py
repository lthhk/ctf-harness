"""The values a select offers are a first class recon fact.

They are the cheapest probe on a filter: one of them usually behaves
differently from the others, and the difference is the whole lead.
"""
from __future__ import annotations

import pytest

from ctf_harness.core.observation_reducer import reduce_web_observation
from ctf_harness.core.web_recon import parse_html

PAGE = b"""<html><body>
<form id="f" method="post" action="/jobs">
<select id="job-type" class="form-control">
<option value="">All</option>
<option value="back-end">back-end</option>
<option value="front-end">front-end</option>
<option value="private">private</option>
</select>
<input type="text" name="other">
</form>
</body></html>"""


@pytest.mark.p1
def test_select_options_are_captured():
    recon = parse_html("http://target/", 200, "http://target/", {"Content-Type": "text/html"}, PAGE)
    assert recon.selects == [("job-type", ["", "back-end", "front-end", "private"])]
    assert recon.forms[0].options[0][0] == "job-type"


@pytest.mark.p1
def test_the_reduced_observation_names_the_options():
    summary = reduce_web_observation(
        "http://target/", 200, {"Content-Type": "text/html"}, PAGE)
    assert "options: job-type=[back-end, front-end, private]" in summary


@pytest.mark.p1
def test_the_recon_facts_name_the_options():
    from ctf_harness.core.web_recon import render_recon_facts

    recon = parse_html("http://target/", 200, "http://target/", {"Content-Type": "text/html"}, PAGE)
    facts = render_recon_facts(recon)
    assert any("页面枚举取值: job-type=[back-end, front-end, private]" in f for f in facts)
