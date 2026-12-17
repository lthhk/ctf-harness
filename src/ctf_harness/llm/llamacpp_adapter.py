"""llama.cpp configuration notes. llama-server exposes an OpenAI-compatible API;
use OpenAICompatClient with its base_url. Tool-call quality must be validated per
model template via the model-compat tests — do not assume parity with vLLM.
Also: never enable llama-server host-filesystem built-in tools; all tool requests
must go through the harness Orchestrator + Executor."""

LLAMACPP_SERVE_HINT = (
    "llama-server -m qwen3-14b-Q4_K_M.gguf --port 8080 \\\n"
    "  --ctx-size 32768 --jinja   # enable tool-use template support\n"
)
