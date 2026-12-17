"""LLM layer: unified gateway with pluggable backends."""

from .base import LLMClient, LLMResponse
from .gateway import Gateway, LLMError
from .mock_adapter import MockLLMClient
from .openai_adapter import OpenAICompatClient

__all__ = ["LLMClient", "LLMResponse", "Gateway", "LLMError", "MockLLMClient", "OpenAICompatClient"]
