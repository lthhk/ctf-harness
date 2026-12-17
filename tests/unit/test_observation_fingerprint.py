"""The stall rule needs an observation identity that survives a clock.

A Django error page renders "Server time: ..." on every response.  Hashing the
raw bytes of two identical requests gives two different hashes, so the model
could repeat the same failing request for ever and the harness would call it
progress.  The fingerprint keeps the information and drops the clock.
"""
from __future__ import annotations

from ctf_harness.core.observation_reducer import observation_fingerprint
from ctf_harness.core.progress import ProgressTracker
from ctf_harness.models.tool import ToolCall


def _page(server_time: str, extra: str = "") -> bytes:
    return f"""<html><head><title>DisallowedHost at /</title></head><body>
<h1>Invalid HTTP_HOST header</h1>
<p>Exception Value: Invalid HTTP_HOST header: '203.0.113.249:32871'.
You may need to add '203.0.113.249' to ALLOWED_HOSTS.</p>
<p>Server time: {server_time}</p>
{extra}
</body></html>""".encode()


def test_two_identical_pages_differing_only_in_time_share_a_fingerprint():
    first = observation_fingerprint("web.request", "HTTP 400 x", _page("Tue, 01 Dec 2026 14:07:55 +0000"))
    second = observation_fingerprint("web.request", "HTTP 400 x", _page("Tue, 01 Dec 2026 14:08:12 +0000"))
    assert first == second


def test_a_different_page_has_a_different_fingerprint():
    first = observation_fingerprint("web.request", "HTTP 400 x", _page("Tue, 01 Dec 2026 14:07:55 +0000"))
    other = observation_fingerprint(
        "web.request", "HTTP 200 x", _page("Tue, 01 Dec 2026 14:07:55 +0000", "<p>Hello, admin</p>"))
    assert first != other


def test_the_stall_rule_fires_on_repeated_requests_with_a_clock():
    tracker = ProgressTracker()
    action = ToolCall(tool_name="web.request", arguments={"url": "http://target/"})
    fingerprints = [
        observation_fingerprint("web.request", "HTTP 400 x",
                                _page(f"Tue, 01 Dec 2026 14:0{minute}:00 +0000"))
        for minute in range(4)
    ]
    states = [
        tracker.assess(action, [f"artifact://sha256/{minute}"], "same", "env",
                       fingerprint=fingerprint)
        for minute, fingerprint in enumerate(fingerprints)
    ]
    assert states[0].state == "new_information"
    assert states[1].state == "unchanged" and states[1].repeat_count == 2
    assert states[3].state == "unchanged" and states[3].repeat_count == 4
    assert tracker.should_hint(states[1])


def test_a_cycle_of_different_pages_is_still_new_information():
    tracker = ProgressTracker()
    action = ToolCall(tool_name="web.request", arguments={"url": "http://target/"})
    first = observation_fingerprint("web.request", "HTTP 200 x", _page("Tue, 01 Dec 2026 14:07:55 +0000"))
    second = observation_fingerprint("web.request", "HTTP 404 x", b"<html><body>Not found</body></html>")
    tracker.assess(action, ["artifact://sha256/a"], "a", "env", fingerprint=first)
    tracker.assess(action, ["artifact://sha256/b"], "b", "env", fingerprint=second)
    third = tracker.assess(action, ["artifact://sha256/a"], "a", "env", fingerprint=first)
    assert third.state == "new_information"


def test_a_non_html_body_is_fingerprinted_by_its_content():
    first = observation_fingerprint("workspace.read", "", b"alpha\nbeta\n")
    same = observation_fingerprint("workspace.read", "", b"alpha\nbeta\n")
    other = observation_fingerprint("workspace.read", "", b"alpha\ngamma\n")
    assert first == same
    assert first != other


def test_a_framework_debug_page_reports_its_exception():
    from ctf_harness.core.observation_reducer import reduce_web_observation

    body = b"""<html><head><title>TypeError at /greet/</title></head><body>
<h1>TypeError at /greet/</h1>
<table><tr><th>Exception Type</th><td>TypeError</td></tr>
<tr><th>Exception Value</th><td>can only concatenate str (not "NoneType") to str</td></tr>
<tr><th>Exception Location</th><td>/app/ssti_demo/views.py, line 9, in greet</td></tr></table>
</body></html>"""
    reduced = reduce_web_observation("http://target/greet/", 500, {}, body)
    assert "framework_exception: TypeError: can only concatenate str" in reduced
