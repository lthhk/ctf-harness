"""Thin vLLM configuration notes. vLLM serves an OpenAI-compatible endpoint,
so OpenAICompatClient is used directly. This module documents the required serve flags."""

VLLM_SERVE_HINT = (
    "vllm serve Qwen/Qwen3-14B \\\n"
    "  --enable-auto-tool-choice \\\n"
    "  --tool-call-parser hermes \\\n"
    "  --reasoning-parser qwen3   # requires vLLM >= 0.9.0\n"
)
# Do not enable YaRN unless real tasks need >32768 tokens. Qwen3 native context is 32768.
