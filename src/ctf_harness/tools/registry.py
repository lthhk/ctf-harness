"""Tool registry + server-side schema validation (design doc §5)."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

import jsonschema

from ..config import Settings


@dataclass
class ToolSpec:
    name: str
    version: str
    description: str
    parameters: dict[str, Any]
    side_effect: str
    allowed_profiles: list[str]
    enabled: bool = True
    requires_authorized_remote: bool = False


class ToolRegistry:
    def __init__(self, settings: Settings | None = None):
        import yaml
        settings = settings or Settings.load()
        self.settings = settings
        path = settings.project_root / "registry" / "tools" / "tools.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        self.tools: dict[str, ToolSpec] = {}
        for t in data.get("tools", []):
            spec = ToolSpec(
                name=t["name"],
                version=str(t.get("version", "1.0")),
                description=t.get("description", ""),
                parameters=t.get("parameters", {"type": "object"}),
                side_effect=t.get("side_effect", "read_only"),
                allowed_profiles=list(t.get("allowed_profiles", [])),
                enabled=bool(t.get("enabled", True)),
                requires_authorized_remote=bool(t.get("requires_authorized_remote", False)),
            )
            self.tools[spec.name] = spec
        self.profile_warnings = self._check_profiles()

    def _check_profiles(self) -> list[str]:
        """The two tool lists (registry and runtime profile) must agree; report the gaps.

        Both directions matter. A profile naming a tool the registry does not
        allow is caught below; a tool the registry allows for a profile whose
        `allowed_tools` omits it is unreachable, and that was how seven tools
        stayed invisible to the model while three code paths told it to use them.
        """
        warnings: list[str] = []
        profiles = self.settings.profiles.get("profiles", {})
        for profile_name, profile in profiles.items():
            allowed = profile.get("allowed_tools", []) or []
            for name in allowed:
                spec = self.tools.get(name)
                if spec is None:
                    warnings.append(f"profile {profile_name} allows unknown tool {name}")
                elif not spec.enabled:
                    warnings.append(f"profile {profile_name} allows disabled tool {name}")
                elif profile_name not in spec.allowed_profiles:
                    warnings.append(
                        f"tool {name} is allowed by profile {profile_name} "
                        f"but not by its own allowed_profiles")
        for name, spec in self.tools.items():
            if not spec.enabled:
                continue
            for profile_name in spec.allowed_profiles:
                profile = profiles.get(profile_name)
                if profile is None:
                    warnings.append(f"tool {name} allows unknown profile {profile_name}")
                    continue
                allowed = profile.get("allowed_tools", []) or []
                # An empty list means "no allow-list", which is not a gap.
                if allowed and name not in allowed:
                    warnings.append(
                        f"tool {name} is unreachable: {profile_name} declares "
                        f"allowed_tools without it")
        return warnings

    def get(self, name: str) -> ToolSpec | None:
        return self.tools.get(name)

    def validate_arguments(self, name: str, arguments: dict[str, Any]) -> list[str]:
        """Validate tool arguments against JSON Schema. Returns list of errors (empty = valid)."""
        spec = self.get(name)
        if spec is None:
            return [f"unknown tool: {name}"]
        # Apply defaults before validation so optional fields are filled.
        args = self.with_defaults(name, arguments)
        validator = jsonschema.Draft202012Validator(spec.parameters)
        errors = sorted(validator.iter_errors(args), key=lambda e: list(e.path))
        return [f"args.{'.'.join(map(str, e.path))}: {e.message}" for e in errors]

    def with_defaults(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        spec = self.get(name)
        if spec is None:
            return copy.deepcopy(arguments)
        args = copy.deepcopy(arguments)
        props = spec.parameters.get("properties", {})
        for key, schema in props.items():
            if key not in args and "default" in schema:
                args[key] = copy.deepcopy(schema["default"])
        return args

    def tools_for_profile(self, profile: str) -> list[ToolSpec]:
        """The single source of truth for what a profile may use.

        The LLM schema and the policy check both read this list, so a tool can
        never be offered to the model and denied at execution time (or the other
        way round). A tool is included when it is enabled and the profile allows
        it; the profile's own allowed_tools list is intersected with it.
        """
        allowed = set(self.settings.profile(profile).get("allowed_tools", []))
        selected: list[ToolSpec] = []
        for spec in self.tools.values():
            if not spec.enabled:
                continue
            if profile not in spec.allowed_profiles:
                continue
            if allowed and spec.name not in allowed:
                continue
            selected.append(spec)
        return selected

    def tool_schemas_for_llm(self, profile: str) -> list[dict[str, Any]]:
        """OpenAI-style tool definitions for allowed, enabled tools."""
        return [{
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": spec.parameters,
            },
        } for spec in self.tools_for_profile(profile)]

    def version_map(self) -> dict[str, str]:
        return {name: spec.version for name, spec in self.tools.items()}
