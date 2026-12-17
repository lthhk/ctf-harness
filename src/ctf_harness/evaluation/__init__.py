"""Evaluation suite runner and metrics (design doc §10)."""

from .metrics import RunRecord, compute_metrics, pass_at_k, summarize_non_real
from .records import record_from_store
from .runner import EvalRunner
from .task_runner import TaskEvalRunner

__all__ = ["EvalRunner", "TaskEvalRunner", "RunRecord", "compute_metrics",
           "record_from_store", "summarize_non_real", "pass_at_k"]
