"""Multi-tag Skill Router: rules first, model selects, evidence can switch (§4.7.3)."""
from __future__ import annotations

import re
from pathlib import Path

from ..adapters.local_dir import LoadedChallenge
from ..models.skill import SkillManifest
from .loader import SkillLoader


class SkillRouter:
    def __init__(self, registry_root: Path):
        self.loader = SkillLoader(registry_root)

    def candidates_with_scores(self, loaded: LoadedChallenge,
                               recon_facts: list) -> list[tuple[int, SkillManifest]]:
        """The matching skills with the score that selected them.

        The score is what tells a real match from an accidental one: a single
        keyword hit is a guess, two hits are evidence.
        """
        recon_text = " ".join(str(item[0]) for item in recon_facts if item)
        text = (loaded.description_text + " " + loaded.spec.title + " " +
                " ".join(loaded.spec.category_hints) + " " + recon_text).lower()
        exts = {Path(p).suffix.lower() for p in loaded.spec.attachments}
        skills = self.loader.load_all()
        scored: list[tuple[int, SkillManifest]] = []
        for skill in skills:
            score = 0
            matchers = skill.matchers or {}
            for kw in matchers.get("keywords", []):
                keyword = str(kw).lower()
                if self._keyword_matches(keyword, text):
                    score += 3
            for ext in matchers.get("extensions", []):
                if ext.lower() in exts:
                    score += 3
            for tag in skill.tags:
                if tag.lower() in text:
                    score += 1
            # A tag alone is too weak: almost every Web task would match every
            # Web skill and the candidate list would stop being a filter.
            if score >= 3:
                scored.append((score, skill))
        # On a score tie, prefer the more specific (shorter) skill id so its
        # narrower knowledge refs are loaded before a broad domain skill's.
        scored.sort(key=lambda x: (-x[0], len(x[1].name)))
        ordered = scored
        router = next((s for s in skills if s.name == "ctf-router"), None)
        if router is not None:
            ordered = [(score, s) for score, s in ordered if s.name != "ctf-router"]
            ordered.insert(0, (0, router))
        return ordered

    @staticmethod
    def _keyword_matches(keyword: str, text: str) -> bool:
        """Single-letter RSA symbols such as n/e/c must not match arbitrary Web
        text; ASCII keywords need a token boundary. Two-character Chinese words
        such as 注入 are meaningful and keep substring matching.

        A dotted or slashed token is a path, not a word: the ".zip" of
        "python39.zip" in a Python traceback must not select the forensics
        skill, whose keyword list contains "zip"."""
        if re.fullmatch(r"[a-z0-9_-]+", keyword):
            if len(keyword) < 3:
                return False
            return re.search(
                rf"(?<![a-z0-9_.\-/]){re.escape(keyword)}(?![a-z0-9_.\-/])",
                text,
            ) is not None
        return len(keyword) >= 2 and keyword in text
