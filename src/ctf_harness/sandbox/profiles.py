"""Runtime profile registry — loads fixed profiles, resolves resources (design doc §4.1.3)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..config import Settings


@dataclass
class ProfileResources:
    cpu: int
    memory_mb: int
    pids_limit: int
    wall_time_seconds: int


class ProfileRegistry:
    def __init__(self, settings: Settings):
        self.settings = settings

    def get(self, name: str) -> dict[str, Any]:
        return self.settings.profile(name)

    def resources(self, name: str) -> ProfileResources:
        cfg = self.get(name).get("resources", {})
        return ProfileResources(
            cpu=int(cfg.get("cpu", 1)),
            memory_mb=int(cfg.get("memory_mb", 2048)),
            pids_limit=int(cfg.get("pids_limit", 128)),
            wall_time_seconds=int(cfg.get("wall_time_seconds", 900)),
        )

    def allowed_tools(self, name: str) -> set[str]:
        return set(self.get(name).get("allowed_tools", []))
