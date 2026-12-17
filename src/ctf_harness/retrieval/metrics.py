"""Retrieval quality metrics (design doc §4.7.5, §8.3)."""
from __future__ import annotations

from typing import Any


def recall_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 0.0
    return len(set(retrieved[:k]) & relevant) / len(relevant)


def mrr(retrieved: list[str], relevant: set[str]) -> float:
    for i, item in enumerate(retrieved, start=1):
        if item in relevant:
            return 1.0 / i
    return 0.0


def ndcg_at_k(retrieved: list[str], relevant: set[str], k: int) -> float:
    import math
    dcg = sum((1.0 / math.log2(i + 2)) for i, item in enumerate(retrieved[:k]) if item in relevant)
    ideal = sum((1.0 / math.log2(i + 2)) for i in range(min(k, len(relevant))))
    return dcg / ideal if ideal else 0.0


def evidence_precision(results: list[dict[str, Any]], relevant_ids: set[str]) -> float:
    if not results:
        return 0.0
    hits = sum(1 for r in results if r.get("result_id") in relevant_ids or
               r.get("source", {}).get("file") in relevant_ids)
    return hits / len(results)


def compute_metrics(retrieved: list[str], relevant: set[str], ks: list[int] | None = None) -> dict[str, float]:
    ks = ks or [1, 3, 5]
    out: dict[str, float] = {}
    for k in ks:
        out[f"recall@{k}"] = recall_at_k(retrieved, relevant, k)
        out[f"ndcg@{k}"] = ndcg_at_k(retrieved, relevant, k)
    out["mrr"] = mrr(retrieved, relevant)
    return out
