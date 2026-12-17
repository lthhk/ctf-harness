"""A flag the model invented is not a candidate.

The model typed FLAG{test} into the input box, the page echoed it back, and
the model submitted it.  The judge said no, three times, and the run ended
without an answer.  A string the target never produced cannot be the answer.
"""
from __future__ import annotations

from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.models.tool import ToolCall


def _env(observations):
    return {"observations": observations}


def _request(url: str, params: dict[str, str]) -> ToolCall:
    return ToolCall(tool_name="web.request", arguments={"url": url, "params": params})


def test_a_string_that_only_the_model_sent_is_self_authored():
    action = _request("http://target/page", {"name": "FLAG{test}"})
    summary = "HTTP 200\nvisible_text: Hello, FLAG{test}"
    assert Orchestrator._is_self_authored(_env([(action, summary)]), "FLAG{test}")


def test_a_string_the_target_produced_is_not_self_authored():
    action = _request("http://target/page", {"name": "x"})
    summary = "HTTP 200\nvisible_text: Hello, FLAG{real}"
    assert not Orchestrator._is_self_authored(_env([(action, summary)]), "FLAG{real}")


def test_a_string_read_from_the_target_stays_valid_even_if_it_is_sent_back():
    read = _request("http://target/page", {"name": "x"})
    observed = "HTTP 200\nvisible_text: FLAG{real}"
    sent = _request("http://target/other", {"name": "FLAG{real}"})
    echoed = "HTTP 200\nvisible_text: Hello, FLAG{real}"
    env = _env([(read, observed), (sent, echoed)])
    assert not Orchestrator._is_self_authored(env, "FLAG{real}")


def test_a_computed_flag_that_was_never_sent_is_not_self_authored():
    action = _request("http://target/page", {"id": "7"})
    summary = "HTTP 200\nvisible_text: id=7"
    assert not Orchestrator._is_self_authored(_env([(action, summary)]), "FLAG{computed}")
