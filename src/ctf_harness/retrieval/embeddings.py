"""Embedding abstraction: deterministic hashing fallback or cloud API (design doc §4.7.4)."""
from __future__ import annotations

import hashlib
import math
import os
from typing import Any

import numpy as np


class Embedder:
    def __init__(self, provider: str = "hashing", dim: int = 256,
                 model_env: str = "EMBED_MODEL", base_env: str = "EMBED_BASE_URL",
                 key_env: str = "EMBED_API_KEY"):
        self.provider = provider
        self.dim = dim
        self.model_env = model_env
        self.base_env = base_env
        self.key_env = key_env

    def embed(self, texts: list[str]) -> np.ndarray:
        if self.provider == "cloud" and self._cloud_available():
            return self._cloud_embed(texts)
        return self._hash_embed(texts)

    def _cloud_available(self) -> bool:
        return bool(os.environ.get(self.base_env) and os.environ.get(self.key_env))

    def _hash_embed(self, texts: list[str]) -> np.ndarray:
        """Deterministic bag-of-character-ngrams hashing. NOT semantic, but valid for
        offline/CI where no embedding endpoint exists. Marked score_type accordingly."""
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, text in enumerate(texts):
            normalized = " ".join(text.lower().split())
            grams = [normalized[j:j+3] for j in range(max(1, len(normalized) - 2))]
            for gram in grams:
                h = int.from_bytes(hashlib.sha256(gram.encode("utf-8")).digest()[:8], "little")
                idx = h % self.dim
                sign = 1.0 if (h >> 63) & 1 else -1.0
                out[i, idx] += sign
            norm = float(np.linalg.norm(out[i]))
            if norm > 0:
                out[i] /= norm
        return out

    def _cloud_embed(self, texts: list[str]) -> np.ndarray:
        from openai import OpenAI
        client = OpenAI(base_url=os.environ[self.base_env], api_key=os.environ[self.key_env])
        resp = client.embeddings.create(model=os.environ.get(self.model_env, "text-embedding-3-small"),
                                        input=texts)
        vecs = np.array([d.embedding for d in resp.data], dtype=np.float32)
        # Normalize
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return vecs / norms
