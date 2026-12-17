"""Post-run experience reflection hook.

A real-model autonomous run triggers reflection only after its terminal state
has been committed.  The work runs in a background daemon thread and uses its
own store connection, so a slow or failing reflection model can never change
the solve result or race the run writer.
"""
from __future__ import annotations

import json
import threading
import traceback
from pathlib import Path
from typing import Any

from ..config import Settings
from ..storage.repository import TERMINAL_STATUSES
from .experience_pipeline import (
    DEFAULT_MIN_CONFIDENCE,
    DEFAULT_MIN_SUPPORT,
    ExperiencePipeline,
)


AUTO_ERROR_RELPATH = Path("experience_candidates") / "auto_reflect_errors.jsonl"


def _error_path(settings: Settings) -> Path:
    return settings.indexes_root / AUTO_ERROR_RELPATH


def record_error(settings: Settings, run_id: str, error: str) -> None:
    """Keep a small failure journal without ever writing into the run log."""
    path = _error_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "run_id": run_id,
        "error": str(error)[:1000],
        "written_at": __import__("datetime").datetime.now().astimezone().isoformat(
            timespec="seconds"),
    }
    try:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def is_learning_run(store: Any, run_id: str) -> tuple[bool, str]:
    """Only terminal real-model autonomous runs enter the experience pool."""
    try:
        snap = store.snapshot(run_id) or {}
    except Exception as exc:  # noqa: BLE001
        return False, f"snapshot unavailable: {type(exc).__name__}: {exc}"
    status = str(snap.get("status") or "").upper()
    if status not in TERMINAL_STATUSES:
        return False, f"run is not terminal ({status or 'unknown'})"
    if str(snap.get("execution_origin") or "") != "real_model":
        return False, f"execution_origin is {snap.get('execution_origin')!r}"
    if str(snap.get("interaction") or "autonomous") != "autonomous":
        return False, f"interaction is {snap.get('interaction')!r}"
    return True, ""


def auto_reflect_run(
    settings: Settings,
    run_id: str,
    *,
    gateway: Any = None,
    model_cfg: dict[str, Any] | None = None,
    promote: bool = True,
    consolidate: bool = False,
    min_support: int = DEFAULT_MIN_SUPPORT,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
) -> dict[str, Any]:
    """Reflect one terminal run, record feedback and rebuild experience files.

    This function is deliberately defensive: every failure is reported in its
    return value (and the small error journal) and never propagates to the
    caller that just finished solving a task.
    """
    store = None
    pipeline = None
    try:
        store = settings.open_store(test=False)
        learnable, reason = is_learning_run(store, run_id)
        if not learnable:
            return {"ok": False, "run_id": run_id, "skipped": True, "reason": reason}

        if gateway is None and model_cfg:
            from ..llm.gateway import Gateway

            gateway = Gateway.build(dict(model_cfg), mock=False, settings=settings)

        pipeline = ExperiencePipeline(settings, store=store, gateway=gateway)
        lessons = pipeline.propose(run_id)
        feedback = pipeline.record_feedback(
            run_id, store=store, min_support=min_support,
            min_confidence=min_confidence, rebuild=False,
        )
        consolidated = pipeline.consolidate(gateway=gateway) if consolidate and gateway else []
        promoted = (pipeline.promote(min_support=min_support, min_confidence=min_confidence)
                    if promote else [])
        return {
            "ok": True,
            "run_id": run_id,
            "lessons": [lesson.to_dict() for lesson in lessons],
            "lesson_count": len(lessons),
            "feedback": feedback,
            "consolidated": len(consolidated),
            "promoted": len(promoted),
        }
    except Exception as exc:  # noqa: BLE001 - reflection must never hurt the solve run
        message = f"{type(exc).__name__}: {exc}"
        record_error(settings, run_id, f"{message}\n{traceback.format_exc()[:1200]}")
        return {"ok": False, "run_id": run_id, "error": message}
    finally:
        if pipeline is not None:
            pipeline.close()
        elif store is not None:
            try:
                store.close()
            except Exception:  # noqa: BLE001
                pass


def _background_worker(settings: Settings, run_id: str,
                      model_cfg: dict[str, Any] | None,
                      promote: bool, consolidate: bool,
                      min_support: int, min_confidence: float) -> None:
    # Re-read configuration in the worker so a closed service object cannot
    # take its store down with it.
    fresh = Settings.load(root=settings.project_root, home=settings.home)
    auto_reflect_run(
        fresh,
        run_id,
        model_cfg=model_cfg,
        promote=promote,
        consolidate=consolidate,
        min_support=min_support,
        min_confidence=min_confidence,
    )


def schedule_auto_reflection(
    settings: Settings,
    run_id: str,
    *,
    model_cfg: dict[str, Any] | None = None,
    promote: bool = True,
    consolidate: bool | None = None,
    min_support: int = DEFAULT_MIN_SUPPORT,
    min_confidence: float = DEFAULT_MIN_CONFIDENCE,
) -> threading.Thread | None:
    """Start the post-run hook without blocking the solve thread.

    The hook is intentionally non-daemon? No: the caller's terminal state is
    already committed, and the process should not be held open by reflection.
    Unprocessed runs are recovered by ``ctf-harness experience sync``.
    """
    cfg = settings.policy.get("experience", {}) or {}
    if cfg.get("auto_reflect", True) is False:
        return None
    if consolidate is None:
        consolidate = bool(cfg.get("auto_consolidate", False))
    thread = threading.Thread(
        target=_background_worker,
        args=(settings, run_id, dict(model_cfg) if model_cfg else None,
              promote, consolidate, min_support, min_confidence),
        name=f"experience-{run_id}",
        daemon=True,
    )
    thread.start()
    return thread
