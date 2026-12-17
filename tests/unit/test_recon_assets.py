"""The asset URLs are leads.

The login page loaded its stylesheet through "/resource?filename=css/...".
That URL is the only sign that the application serves files by name, and it
is where the flag was.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import reduce_web_observation
from ctf_harness.core.web_recon import parse_html, render_recon_facts

HTML = b"""<html><head>
<link rel="stylesheet" href="/resource?filename=css/bootstrap.min.css">
<link rel="stylesheet" href="/static/css/style.css">
<script src="/resource?filename=js/app.js"></script>
</head><body><img src="/static/img/logo.png"><a href="/page">page</a></body></html>"""


def test_the_assets_are_collected():
    result = parse_html("http://target/", 200, "http://target/", {}, HTML)
    assert "/resource?filename=css/bootstrap.min.css" in result.assets
    assert "/resource?filename=js/app.js" in result.assets
    assert "/static/img/logo.png" in result.assets
    # A link is not an asset.
    assert "/page" not in result.assets


def test_the_observation_shows_the_assets():
    reduced = reduce_web_observation("http://target/", 200, {}, HTML)
    assert "assets:" in reduced
    assert "/resource?filename=css/bootstrap.min.css" in reduced


def test_the_recon_facts_show_the_assets():
    result = parse_html("http://target/", 200, "http://target/", {}, HTML)
    facts = render_recon_facts(result)
    assert any("静态资源" in fact and "resource?filename" in fact for fact in facts)
