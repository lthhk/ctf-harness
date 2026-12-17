"""Configuration loader: env vars + YAML configs, single trusted source of truth.

`CTF_HARNESS_HOME` selects the data root (default: project root). Run records,
indexes and the runtime database live under it; the validators directory always
stays with the project so the secret digests are never relocated by the model or
the executor.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
HOME_ENV = "CTF_HARNESS_HOME"


def load_yaml(rel_path: str, root: Path | None = None) -> dict[str, Any]:
    path = (Path(root) if root is not None else PROJECT_ROOT) / rel_path
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def _load_dotenv(path: Path) -> None:
    """Read `.env` into the environment, without overriding what is already set.

    The console and the runs have to see the same credentials: a console that
    reports "no model configured" while the runs talk to a model is lying.
    """
    if not path.is_file():
        return
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        return


def _load_defaults(path: Path) -> dict[str, str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in (data or {}).items()} if isinstance(data, dict) else {}


@dataclass(frozen=True)
class EffectiveConfig:
    """Frozen per-run model configuration; the Gateway receives exactly this."""

    model_id: str
    backend: str
    effective_context_window: int
    max_output_tokens: int
    thinking: bool
    sampling: dict[str, Any]
    request_timeout: int = 120
    retries: int = 2
    model_revision: str = "unknown"
    tokenizer_revision: str = "unknown"
    quantization: str | None = None
    credentials: str = "unknown"
    digest: str = field(default="", compare=False)

    def input_budget(self, reserve_system_tokens: int = 1024, safety_margin: int = 512) -> int:
        return max(1, self.effective_context_window - self.max_output_tokens
                   - reserve_system_tokens - safety_margin)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def with_overrides(self, **changes: Any) -> "EffectiveConfig":
        """Return a new frozen config; the digest covers every effective field."""
        data = {**self.to_dict(), **changes}
        digest = "sha256:" + hashlib.sha256(json.dumps(
            data, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()
        return EffectiveConfig(**{**data, "digest": digest})


@dataclass
class Settings:
    project_root: Path = PROJECT_ROOT
    home: Path | None = None
    models: dict[str, Any] = field(default_factory=dict)
    defaults: dict[str, str] = field(default_factory=dict)
    profiles: dict[str, Any] = field(default_factory=dict)
    policy: dict[str, Any] = field(default_factory=dict)
    retrieval: dict[str, Any] = field(default_factory=dict)
    console: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, root: Path | None = None, home: Path | None = None,
             env_file: bool = False) -> "Settings":
        """The configuration.

        `env_file=True` reads the project's `.env` into the environment first.
        The console uses it so that it reports the same credentials the runs
        use; the commands keep the environment they were started with, and the
        tests keep the "no credential" case they check.
        """
        s = cls()
        if root is not None:
            s.project_root = Path(root)
        s.home = Path(home or os.environ.get(HOME_ENV) or s.project_root)
        if env_file:
            _load_dotenv(s.project_root / ".env")
        s.models = load_yaml("config/models.yaml", s.project_root)
        s.profiles = load_yaml("config/runtime_profiles.yaml", s.project_root)
        s.policy = load_yaml("config/policy.yaml", s.project_root)
        s.retrieval = load_yaml("config/retrieval.yaml", s.project_root)
        s.console = load_yaml("config/console.yaml", s.project_root)
        s.defaults = _load_defaults(s.defaults_path)
        return s

    def reload_config(self) -> None:
        """Re-read the configuration files into this instance.

        The console edits the configuration; the service has to see it without
        being restarted (a restart would interrupt the runs it is reporting on).
        """
        self.models = load_yaml("config/models.yaml", self.project_root)
        self.profiles = load_yaml("config/runtime_profiles.yaml", self.project_root)
        self.policy = load_yaml("config/policy.yaml", self.project_root)
        self.retrieval = load_yaml("config/retrieval.yaml", self.project_root)
        self.console = load_yaml("config/console.yaml", self.project_root)
        self.defaults = _load_defaults(self.defaults_path)

    # ---------- runtime defaults (what new runs use unless told otherwise) ----------
    @property
    def defaults_path(self) -> Path:
        """Where the console's chosen defaults live. Runtime state, not config."""
        return self.runtime_root / "console_defaults.json"

    def default_model_profile(self) -> str | None:
        name = str(self.defaults.get("model_profile") or "")
        return name or None

    def default_budget_profile(self) -> str | None:
        name = str(self.defaults.get("budget_profile") or "")
        return name or None

    def save_defaults(self, model_profile: str | None = None,
                      budget_profile: str | None = None) -> dict[str, str]:
        """Record the defaults a new run uses when it names no profile."""
        current = dict(self.defaults)
        if model_profile is not None:
            current["model_profile"] = model_profile
        if budget_profile is not None:
            current["budget_profile"] = budget_profile
        self.defaults_path.parent.mkdir(parents=True, exist_ok=True)
        self.defaults_path.write_text(
            json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.defaults = current
        return current

    # --- paths (all derived; never passed around as ad-hoc constants) ---
    @property
    def var_root(self) -> Path:
        return self.home / "var"

    @property
    def runs_root(self) -> Path:
        return self.var_root / "runs"

    def home_path(self, configured: str, fallback: Path) -> Path:
        """Resolve a configured path against the data root unless it is already absolute."""
        raw = self.console.get("storage", {}).get(configured)
        return Path(raw) if raw and Path(raw).is_absolute() else (self.home / raw if raw else fallback)

    @property
    def runtime_root(self) -> Path:
        return self.var_root / "runtime"

    @property
    def runtime_db_path(self) -> Path:
        return self.home_path("formal_db", self.runtime_root / "harness.sqlite3")

    @property
    def test_db_path(self) -> Path:
        return self.home_path("test_db", self.test_root / "harness.sqlite3")

    @property
    def import_diagnostics_root(self) -> Path:
        return self.home_path("import_diagnostics", self.runtime_root / "import-diagnostics")

    @property
    def test_root(self) -> Path:
        return self.var_root / "test"

    # --- console ---
    def console_setting(self, section: str, key: str, default: Any = None) -> Any:
        return self.console.get(section, {}).get(key, default)

    def page_size(self, requested: int | None) -> int:
        default = int(self.console_setting("pagination", "default_page_size", 50))
        upper = int(self.console_setting("pagination", "max_page_size", 500))
        return max(1, min(int(requested or default), upper))

    def open_database(self, test: bool = False) -> Any:
        from .storage.database import Database
        return Database(self.test_db_path if test else self.runtime_db_path)

    def open_store(self, test: bool = False) -> Any:
        """Formal runs and test executions are stored in separate databases."""
        from .storage.repository import SqliteRunStore, TestRepository
        return TestRepository(self.open_database(test=True)) if test else SqliteRunStore(self.open_database())

    def experiment_defaults(self) -> dict[str, Any]:
        """The declared factors of an experiment; a run may override them."""
        defaults = {"knowledge": True, "skills": True, "plan_memory": True,
                    "progress_policy": True}
        defaults.update(self.policy.get("experiment", {}) or {})
        return {key: bool(value) for key, value in defaults.items()}

    @property
    def indexes_root(self) -> Path:
        return self.home / "indexes"

    @property
    def validators_root(self) -> Path:
        return self.project_root / "validators"

    @property
    def legacy_runs_root(self) -> Path:
        return self.project_root / "runs"

    @property
    def skill_registry_root(self) -> Path:
        return self.project_root / "skill_registry"

    # --- model config ---
    def model_config(self, name: str | None = None) -> dict[str, Any]:
        name = name or self.models.get("default", "qwen3-14b")
        return self.models.get("models", {}).get(name, {})

    def output_limit(self, name: str | None = None, thinking: bool | None = None) -> int:
        """The output cap for this model in this mode.

        Reasoning tokens come out of the same budget as the action, so a
        reasoning model needs a bigger cap to still have room to act.
        """
        cfg = self.model_config(name)
        ctx = cfg.get("context", {})
        if thinking is None:
            thinking = bool(cfg.get("thinking_default", True))
        base = int(ctx.get("max_output_tokens", 2048))
        if not thinking:
            return base
        return int(ctx.get("max_output_tokens_thinking", base))

    def model_sampling(self, name: str | None = None, thinking: bool | None = None) -> dict[str, Any]:
        cfg = self.model_config(name)
        sampling = cfg.get("sampling", {})
        if thinking is None:
            thinking = bool(cfg.get("thinking_default", True))
        key = "thinking" if thinking else "non_thinking"
        params = dict(sampling.get(key, {}))
        params["max_output_tokens"] = self.output_limit(name, thinking)
        return params

    def mock_script_path(self) -> Path | None:
        """The scripted mock responses, from the `mock` model entry.

        The entry lives under `models:` like every other model; a top-level
        `mock:` section is still accepted so an older config keeps working.
        """
        entry = self.models.get("models", {}).get("mock") or {}
        if not isinstance(entry, dict):
            entry = {}
        rel = entry.get("scripted_responses") or (self.models.get("mock") or {}).get("scripted_responses")
        return (self.project_root / rel) if rel else None

    def input_budget(self, name: str | None = None, thinking: bool | None = None) -> int:
        """Available input tokens = max_model_len - output - reserve - margin. Never hardcode 28K."""
        cfg = self.model_config(name)
        ctx = cfg.get("context", {})
        max_len = int(ctx.get("max_model_len", 32768))
        output = self.output_limit(name, thinking)
        reserve = int(ctx.get("reserve_system_tokens", 1024))
        margin = int(ctx.get("safety_margin", 512))
        return max(1, max_len - output - reserve - margin)

    def build_effective_config(
        self,
        model: str | None = None,
        thinking: bool | None = None,
        max_output_tokens: int | None = None,
    ) -> EffectiveConfig:
        """Merge model defaults with the caller's overrides and freeze the result.

        An explicitly named profile that does not exist is an error: silently
        falling back to an empty config would send requests for a model id that
        is only the name the caller typed.
        """
        # A run that names no profile uses the default the console set, then the
        # configured default.
        name = model or self.default_model_profile() or self.models.get("default", "qwen3-14b")
        known = self.models.get("models", {}) or {}
        if model is not None and model not in known:
            raise ValueError(f"unknown model profile: {model!r} (known: {sorted(known)})")
        cfg = self.model_config(name)
        ctx = cfg.get("context", {})
        resolved_thinking = bool(
            cfg.get("thinking_default", True) if thinking is None else thinking
        )
        output = int(max_output_tokens or self.output_limit(name, resolved_thinking))
        effective = EffectiveConfig(
            model_id=str(cfg.get("model_id", name)),
            backend=str(cfg.get("backend", "openai-compatible")),
            effective_context_window=int(ctx.get("max_model_len", 32768)),
            max_output_tokens=output,
            thinking=resolved_thinking,
            sampling={k: v for k, v in self.model_sampling(name, resolved_thinking).items()
                      if k != "max_output_tokens"},
            request_timeout=int(cfg.get("timeouts", {}).get("request_s", 120)),
            retries=int(cfg.get("timeouts", {}).get("retries", 2)),
            model_revision=str(cfg.get("model_revision") or "unknown"),
            tokenizer_revision=str(cfg.get("tokenizer_revision") or "unknown"),
            quantization=cfg.get("quantization"),
            credentials=self._credentials_state(cfg),
        )
        body = json.dumps(effective.to_dict(), sort_keys=True, ensure_ascii=False, default=str)
        return EffectiveConfig(**{**effective.to_dict(), "digest": "sha256:" + hashlib.sha256(
            body.encode("utf-8")).hexdigest()})

    @staticmethod
    def _credentials_state(cfg: dict[str, Any]) -> str:
        if cfg.get("backend") == "mock":
            return "not_required"
        if not cfg.get("requires_key", True):
            # An anonymous endpoint needs no credential; the endpoint still has to
            # be known, so a missing base url is still a missing configuration.
            endpoint = cfg.get("base_url") or os.environ.get(
                cfg.get("base_url_env", "LLM_BASE_URL"), "")
            return "configured" if endpoint else "missing"
        names = [cfg.get("api_key_env", "LLM_API_KEY")]
        if not cfg.get("base_url"):
            # A profile with a fixed endpoint needs no base url in the env.
            names.append(cfg.get("base_url_env", "LLM_BASE_URL"))
        if all(os.environ.get(name) for name in names):
            return "configured"
        return "missing"

    def env_secret_names(self) -> list[str]:
        return list(self.policy.get("secret_env_blacklist", []))

    def max_output_bytes(self) -> int:
        return int(self.policy.get("budgets", {}).get("max_output_bytes_to_model", 8192))

    def max_artifact_bytes(self) -> int:
        return int(self.policy.get("budgets", {}).get("max_artifact_bytes_to_store", 4 * 1024 * 1024))

    def budget_profile(self, name: str = "default") -> dict[str, Any]:
        profiles = self.policy.get("budget_profiles", {})
        if profiles and name not in profiles:
            # A typo must not silently buy the smaller legacy budget: a Range run
            # would be cut off at 60 tool calls without anything saying why.
            raise ValueError(f"unknown budget profile: {name!r} (known: {sorted(profiles)})")
        profile = dict(profiles.get(name, {}))
        if not profile:
            legacy = self.policy.get("budgets", {})
            profile = {
                "max_tokens": legacy.get("max_tokens", 200000),
                "max_tool_calls": legacy.get("max_tool_calls", 60),
                "max_wall_time_s": legacy.get("max_wall_time_s", 1800),
                "no_progress_feedback_after": legacy.get("no_progress_feedback_after",
                                                         legacy.get("max_no_progress", 5)),
                "max_flag_rejections": legacy.get("max_flag_rejections", 3),
            }
        profile.setdefault("max_steps", profile.get("max_tool_calls", 60))
        return profile

    def executor_config(self) -> dict[str, Any]:
        """Execution backend selection and Docker settings (policy.yaml, control side only)."""
        return dict(self.policy.get("executor", {}))

    def executor_backend(self) -> str:
        return str(self.executor_config().get("backend", "local-subprocess"))

    def profile(self, name: str) -> dict[str, Any]:
        return self.profiles.get("profiles", {}).get(name, self.profiles.get("profiles", {}).get("base", {}))
