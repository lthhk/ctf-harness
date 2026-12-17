"""Agent action parsing: validate raw LLM output into AgentAction (design doc §4.2.2)."""
from __future__ import annotations

import json
import re
from typing import Any

from ..models.tool import AgentAction, FinishAction, ToolCall


def extract_json(text: str) -> dict[str, Any]:
    """Extract the first JSON object from raw model text (handles ```json fences)."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        return json.loads(fenced.group(1))
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("no JSON object found in model output")
    return json.loads(text[start:end + 1])


def parse_action(raw: str | dict[str, Any]) -> AgentAction:
    """Parse and Pydantic-validate a model action. Application-side validation is mandatory."""
    try:
        obj = extract_json(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in model output: {exc}") from exc
    if not isinstance(obj, dict):
        raise ValueError("model output is not a JSON object")
    kind = obj.get("kind")
    if kind == "tool_call":
        return ToolCall(**obj)
    if kind == "finish":
        return FinishAction(**obj)
    raise ValueError(f"unknown action kind: {kind!r}")


def parse_response(resp: Any) -> AgentAction:
    """Native tool calls and the legacy JSON protocol yield the same action object."""
    if resp.tool_calls:
        return parse_tool_calls(resp.tool_calls)[0]
    return parse_action(resp.text)


def parse_tool_calls(tool_calls: list[dict[str, Any]]) -> list[AgentAction]:
    """Convert every OpenAI-style function call; order is preserved for result pairing."""
    return [parse_tool_call(tc.get("function", {})) for tc in tool_calls]


def parse_tool_call(function: dict[str, Any]) -> ToolCall:
    """Convert an OpenAI-style function call into the harness ToolCall.

    OpenAI-compatible backends normally return the tool name separately from
    its argument object. The harness protocol also permits a full action object
    in the arguments for compatibility with backends that wrap it that way.
    """
    name = str(function.get("name", "")).strip()
    raw_args = function.get("arguments", {})
    if isinstance(raw_args, str):
        raw_args = json.loads(raw_args) if raw_args.strip() else {}
    if not isinstance(raw_args, dict):
        raise ValueError("tool arguments must be a JSON object")

    if raw_args.get("kind") in ("tool_call", "finish"):
        action = parse_action(raw_args)
        if isinstance(action, ToolCall):
            return action
        raise ValueError("tool_calls must contain a tool_call action")

    if not name:
        raise ValueError("tool call is missing function name")
    return ToolCall(
        kind="tool_call",
        tool_name=name,
        arguments=raw_args,
    )
