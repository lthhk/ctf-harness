"""WP1: per-request accounting in the Gateway against a local fake OpenAI endpoint."""
from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from ctf_harness.llm.base import ModelOrigin, ModelCallRecord
from ctf_harness.llm.gateway import Gateway, LLMError
from ctf_harness.llm.openai_adapter import OpenAICompatClient

MODEL_CFG = {
    "backend": "openai-compatible",
    "model_id": "fake-model",
    "base_url_env": "FAKE_BASE_URL",
    "api_key_env": "FAKE_API_KEY",
    "context": {"max_output_tokens": 512},
    "timeouts": {"request_s": 5, "retries": 1},
}


class _Handler(BaseHTTPRequestHandler):
    script: list[dict] = []
    requests: list[dict] = []

    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        _Handler.requests.append({"path": self.path, "body": body})
        step = _Handler.script[min(len(_Handler.requests) - 1, len(_Handler.script) - 1)]
        status = step.get("status", 200)
        payload = {
            "id": step.get("id", "req-1"),
            "choices": [{"index": 0, "finish_reason": step.get("finish_reason", "stop"),
                         "message": {"role": "assistant", "content": step.get("content", "{}"),
                                     "tool_calls": None}}],
            **({"usage": step["usage"]} if "usage" in step else {}),
        }
        raw = json.dumps(payload if status == 200 else {"error": {"message": "boom"}}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


@pytest.fixture
def fake_endpoint(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    _Handler.script, _Handler.requests = [], []
    # The endpoint is loopback; some httpx builds cannot parse e.g. "[::1]" in NO_PROXY.
    for name in list(os.environ):
        if name.lower() in ("http_proxy", "https_proxy", "all_proxy", "no_proxy"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("FAKE_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("FAKE_API_KEY", "test-key")
    yield _Handler
    server.shutdown()
    server.server_close()


def _gateway() -> Gateway:
    return Gateway(OpenAICompatClient.from_config(MODEL_CFG), MODEL_CFG, retries=2, retry_delay=0)


def test_reported_usage_is_recorded_per_request(fake_endpoint):
    fake_endpoint.script = [{"usage": {"prompt_tokens": 100, "completion_tokens": 20}}]
    gw = _gateway()
    resp = gw.generate([{"role": "user", "content": "hi"}], [], turn_id="T-001")
    assert gw.origin is ModelOrigin.REAL_MODEL
    assert resp.usage_source == "reported" and (resp.input_tokens, resp.output_tokens) == (100, 20)
    assert len(gw.calls) == 1 and isinstance(gw.calls[0], ModelCallRecord)
    assert gw.calls[0].attempt == 1 and gw.calls[0].turn_id == "T-001" and gw.calls[0].ok
    assert (gw.total_input_tokens, gw.total_output_tokens) == (100, 20)
    assert gw.unknown_usage_calls == 0
    assert fake_endpoint.requests[0]["path"] == "/v1/chat/completions"
    assert fake_endpoint.requests[0]["body"]["max_tokens"] == 512


def test_missing_usage_is_unknown_never_zero(fake_endpoint):
    fake_endpoint.script = [{}]
    gw = _gateway()
    resp = gw.generate([], [])
    assert resp.input_tokens is None and resp.output_tokens is None
    assert resp.usage_source == "unknown"
    assert gw.calls[0].usage_source == "unknown"
    assert gw.total_input_tokens == 0 and gw.unknown_usage_calls == 1
    assert gw.calls[0].input_tokens is None


def test_retry_emits_one_record_per_attempt(fake_endpoint):
    fake_endpoint.script = [{"status": 500}, {"status": 500, "id": "req-2"},
                            {"id": "req-3", "usage": {"prompt_tokens": 10, "completion_tokens": 2}}]
    seen: list[ModelCallRecord] = []
    gw = _gateway()
    gw.add_observer(seen.append)
    resp = gw.generate([], [], observer=seen.append)
    assert [c.attempt for c in gw.calls] == [1, 2, 3]
    assert [c.ok for c in gw.calls] == [False, False, True]
    assert gw.calls[0].error_code == "server_error" and gw.calls[0].usage_source == "unknown"
    assert resp.request_id == "req-3" and gw.calls[2].request_id == "req-3"
    assert len(fake_endpoint.requests) == 3
    assert len(seen) == 6  # registered observer + per-call observer


def test_non_retryable_error_raises_without_retry(fake_endpoint):
    fake_endpoint.script = [{"status": 401}]
    gw = _gateway()
    with pytest.raises(LLMError) as exc:
        gw.generate([], [])
    assert exc.value.error_code == "auth_error"
    assert len(fake_endpoint.requests) == 1 and len(gw.calls) == 1


def test_exhausted_retries_raise_llm_error(fake_endpoint):
    fake_endpoint.script = [{"status": 503}]
    gw = _gateway()
    with pytest.raises(LLMError) as exc:
        gw.generate([], [])
    assert exc.value.error_code == "server_error"
    assert [c.attempt for c in gw.calls] == [1, 2, 3] and not any(c.ok for c in gw.calls)
    assert len(fake_endpoint.requests) == 3


def test_finish_reason_length_is_surfaced(fake_endpoint):
    fake_endpoint.script = [{"finish_reason": "length", "content": "truncated",
                             "usage": {"prompt_tokens": 5, "completion_tokens": 8}}]
    gw = _gateway()
    resp = gw.generate([], [])
    assert resp.finish_reason == "length" and resp.text == "truncated"
    assert gw.calls[0].finish_reason == "length" and gw.calls[0].purpose == "action"


def test_a_permanent_quota_error_is_not_retried():
    """An exhausted account is not a burst limit; retrying it wastes the budget."""
    import openai

    from ctf_harness.llm.openai_adapter import classify_openai_error

    request = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
    response = httpx.Response(429, request=request,
                              json={"error": {"message": "insufficient balance"}})
    error = openai.RateLimitError("insufficient balance", response=response, body=None)
    code, retryable = classify_openai_error(error)
    assert code == "quota_exhausted" and retryable is False


def test_a_temporary_rate_limit_stays_retryable():
    import openai

    from ctf_harness.llm.openai_adapter import classify_openai_error

    request = httpx.Request("POST", "https://api.example.com/v1/chat/completions")
    response = httpx.Response(429, request=request, json={"error": {"message": "rate limited"}})
    error = openai.RateLimitError("rate limited", response=response, body=None)
    code, retryable = classify_openai_error(error)
    assert code == "rate_limited" and retryable is True
