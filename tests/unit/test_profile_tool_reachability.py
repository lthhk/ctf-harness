"""No tool may be declared for a profile and then be unreachable in it.

`tools_for_profile` intersects the registry's `allowed_profiles` with the
profile's own `allowed_tools`. Seven tools were declared for every profile and
listed in none of them, so the model never saw them - while the executor's job
hints and the orchestrator's background-job gate told it to poll
`sandbox.job_status` / `sandbox.job_output`. `_check_profiles` only looked one
way and said nothing.
"""
from __future__ import annotations

from ctf_harness.config import Settings
from ctf_harness.tools.registry import ToolRegistry

#: Declared but intentionally not offered: the CTFd control plane is opt-in and
#: its tools stay disabled, so a profile naming them is not a gap.
INTENTIONAL = ("ctfd.list_challenges", "ctfd.submit")


def test_every_enabled_tool_is_reachable_from_a_profile_it_declares():
    settings = Settings.load()
    registry = ToolRegistry(settings)
    unreachable = [w for w in registry.profile_warnings
                   if "unreachable" in w
                   and not any(name in w for name in INTENTIONAL)]
    assert unreachable == [], unreachable


def test_the_registry_reports_an_unreachable_tool():
    settings = Settings.load()
    profile = settings.profiles["profiles"]["web-basic"]
    profile["allowed_tools"] = [n for n in profile["allowed_tools"] if n != "notes.pin"]
    warnings = ToolRegistry(settings).profile_warnings
    assert any("notes.pin is unreachable" in w for w in warnings), warnings
