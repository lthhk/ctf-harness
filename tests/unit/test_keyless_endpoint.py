"""An OpenAI-compatible endpoint that needs no credential.

Two traps this pins down:

* the SDK always sends `Authorization: Bearer <api_key>`, and an anonymous
  endpoint rejects a placeholder bearer with 401 - the header has to be blanked;
* `LLM_MODEL` in the environment is the id of *another* deployment, and the
  adapter prefers the environment over the profile, so a profile that does not
  redirect `model_env` would send the wrong model name.
"""
from __future__ import annotations

import pytest

from ctf_harness.config import Settings
from ctf_harness.llm.openai_adapter import OpenAICompatClient


def test_a_keyless_profile_is_configured_without_any_credential(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    settings = Settings.load()
    cfg = settings.model_config("keyless-example")
    assert cfg.get("requires_key") is False
    assert settings._credentials_state(cfg) == "configured"
    assert settings.build_effective_config("keyless-example").credentials == "configured"


def test_a_keyless_profile_without_an_endpoint_is_still_missing(monkeypatch):
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    assert Settings._credentials_state({"requires_key": False}) == "missing"


def test_a_keyed_profile_still_needs_its_key(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="requires base_url and api_key"):
        OpenAICompatClient.from_config({"base_url": "http://x/v1", "api_key_env": "LLM_API_KEY"})
    assert Settings._credentials_state({"base_url": "http://x/v1"}) == "missing"


def test_the_keyless_client_sends_no_authorization_header(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    client = OpenAICompatClient.from_config({
        "base_url": "http://anon/v1", "requires_key": False, "model_id": "example-model",
        "model_env": "LLM_MODEL_KEYLESS",
    })
    assert client.client.default_headers.get("Authorization") == ""


def test_a_keyed_client_keeps_its_authorization_header(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "secret")
    client = OpenAICompatClient.from_config({"base_url": "http://x/v1", "model_id": "m"})
    assert "Authorization" not in (client.client.default_headers or {})


def test_the_profile_model_id_is_not_overridden_by_another_deployments_env(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", "Qwen/Qwen3-14B")  # the other endpoint's id
    settings = Settings.load()
    assert settings.model_config("keyless-example")["model_env"] == "LLM_MODEL_KEYLESS"
    client = OpenAICompatClient.from_config(dict(settings.model_config("keyless-example")))
    assert client.model == "example-model"
