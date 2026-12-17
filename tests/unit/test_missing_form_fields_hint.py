"""A form that needs a session is still a form.

The recon runs before the agent is logged in, so the profile form was unknown
and the agent posted one field of five.  The server answered with a bare
"400 Bad Request" and the agent had no way to tell what was missing.
"""
from __future__ import annotations

from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.models.tool import ToolCall

PAGE = b"""<html><body><form method="post" action="/profile">
<input name="first_name" value="H"><input name="last_name" value="A">
<input name="email" type="email" value="a@b.c">
<input name="profile_picture" type="file">
<input name="profile_picture_url" type="url">
</form></body></html>"""


def _orchestrator() -> Orchestrator:
    return Orchestrator(settings=__import__(
        "ctf_harness.config", fromlist=["Settings"]).Settings.load())


def test_the_fields_are_learned_from_the_page_and_the_gap_is_named():
    orch = _orchestrator()
    orch._learn_form_fields("http://target/profile", 200, PAGE)
    action = ToolCall(tool_name="web.request", arguments={
        "url": "http://target/profile", "method": "POST",
        "data": "profile_picture_url=http://localhost/x",
    })
    hint = orch._missing_parameter_hint(action)
    assert hint is not None
    assert "first_name" in hint and "last_name" in hint and "email" in hint
    assert "profile_picture_url" not in hint.split("缺了")[1]


def test_a_complete_request_gets_no_hint():
    orch = _orchestrator()
    orch._learn_form_fields("http://target/profile", 200, PAGE)
    action = ToolCall(tool_name="web.request", arguments={
        "url": "http://target/profile", "method": "POST",
        "data": "first_name=H&last_name=A&email=a@b.c&profile_picture_url=http://localhost/x",
    })
    assert orch._missing_parameter_hint(action) is None
