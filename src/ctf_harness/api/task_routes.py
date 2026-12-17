"""The task registry: create, import, delete, and the task queue.

These routes are kept apart from the rest of the API because they act on the
task list rather than on a run: the console needs to put tasks into the list
and take them out again, and to run several of them one after another.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from ..service import RunService
from ..service.task_queue import TaskQueue
from ..service.task_registry import TaskRegistry


def build_task_router(service: RunService, queue: TaskQueue) -> APIRouter:
    router = APIRouter()

    @router.get("/tasks/template")
    def task_template() -> dict[str, Any]:
        """The task file the operator fills in - one file for every mode."""
        return TaskRegistry(service).template()

    @router.post("/tasks/import")
    def import_tasks(payload: dict[str, Any]) -> dict[str, Any]:
        """Register every task of a task file.

        The file is either a path on the server or the content the browser
        uploaded; an uploaded file is kept under var/runtime/task_imports.
        """
        return TaskRegistry(service).import_catalog(
            path=str(payload.get("path") or "").strip() or None,
            content=payload.get("content"),
            filename=str(payload.get("filename") or "").strip() or None)

    @router.post("/tasks", status_code=201)
    def create_task(payload: dict[str, Any]) -> dict[str, Any]:
        """Register one task, from a task file or from a local directory."""
        return TaskRegistry(service).create(
            str(payload.get("source_kind") or "catalog").strip(),
            str(payload.get("source_ref") or "").strip(),
            str(payload.get("challenge_id") or "").strip() or None)

    @router.delete("/tasks/{task_id}")
    def delete_task(task_id: str, force: bool = Query(False)) -> dict[str, Any]:
        """Remove a task from the list; its runs keep their own record."""
        return TaskRegistry(service).delete(task_id, force=force)

    @router.get("/task-queue")
    def queue_status() -> dict[str, Any]:
        """What the queue is doing now."""
        return queue.status()

    @router.delete("/task-queue")
    def clear_queue() -> dict[str, Any]:
        """Drop the record of the queue."""
        return queue.clear()

    @router.post("/task-queue/stop")
    def stop_queue() -> dict[str, Any]:
        """Stop the queue after the task that is running."""
        return queue.stop()

    @router.post("/task-queue")
    def start_queue(payload: dict[str, Any]) -> dict[str, Any]:
        """Run the tasks one after another."""
        task_ids = payload.get("task_ids") or []
        thinking = payload.get("thinking_override")
        return queue.start(
            [str(task_id) for task_id in task_ids],
            model_profile=str(payload.get("model_profile") or "").strip() or None,
            budget_profile=str(payload.get("budget_profile") or "").strip() or None,
            thinking_override=None if thinking is None else bool(thinking),
            mock=bool(payload.get("mock")))

    return router
