"""A request without the field the endpoint expects teaches nothing.

The recon finds the input points and the observation states the field names;
the model still sends the bare endpoint. The harness says so once the request
comes back, because the default answer is not evidence.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from ctf_harness.core.orchestrator import Orchestrator
from ctf_harness.models.tool import ToolCall


def _orchestrator(tmp_path) -> Orchestrator:
    from ctf_harness.config import Settings

    settings = Settings.load()
    settings.home = tmp_path
    return Orchestrator(settings=settings)


def test_a_bare_request_to_a_known_form_gets_a_hint(tmp_path):
    orchestrator = _orchestrator(tmp_path)
    orchestrator._form_fields["127.0.0.1:8080/api/search"] = ["kw"]
    action = ToolCall(tool_name="web.request",
                      arguments={"url": "http://127.0.0.1:8080/api/search"})
    hint = orchestrator._missing_parameter_hint(action)
    assert hint is not None
    assert "kw" in hint


def test_a_request_with_the_field_gets_no_hint(tmp_path):
    orchestrator = _orchestrator(tmp_path)
    orchestrator._form_fields["127.0.0.1:8080/api/search"] = ["kw"]
    action = ToolCall(tool_name="web.request",
                      arguments={"url": "http://127.0.0.1:8080/api/search?kw=test"})
    assert orchestrator._missing_parameter_hint(action) is None


def test_an_unknown_endpoint_gets_no_hint(tmp_path):
    orchestrator = _orchestrator(tmp_path)
    action = ToolCall(tool_name="web.request",
                      arguments={"url": "http://127.0.0.1:8080/other"})
    assert orchestrator._missing_parameter_hint(action) is None


def test_only_web_requests_are_considered(tmp_path):
    orchestrator = _orchestrator(tmp_path)
    orchestrator._form_fields["127.0.0.1:8080/api/search"] = ["kw"]
    action = ToolCall(tool_name="knowledge.lookup", arguments={"query": "x"})
    assert orchestrator._missing_parameter_hint(action) is None


def test_a_file_field_points_at_the_upload_path(tmp_path):
    """A file field cannot be sent as a parameter; the model has to build a file."""
    orchestrator = _orchestrator(tmp_path)
    orchestrator._file_fields["127.0.0.1:8080/"] = ["pickle_file"]
    action = ToolCall(tool_name="web.request",
                      arguments={"url": "http://127.0.0.1:8080/"})
    hint = orchestrator._missing_parameter_hint(action)
    assert hint is not None
    assert "pickle_file" in hint
    assert "web.upload" in hint
    assert "workspace_path" in hint
