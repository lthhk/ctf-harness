"""The queue that runs several tasks one after another."""
from __future__ import annotations

import time

import pytest

from ctf_harness.config import Settings
from ctf_harness.service import Conflict, InvalidArgument
from ctf_harness.service.task_queue import TaskQueue


class FakeStore:
    def __init__(self, task_ids):
        self._tasks = {task_id: {"task_id": task_id, "challenge_id": task_id}
                       for task_id in task_ids}

    def get_task(self, task_id):
        return self._tasks[task_id]

    def list_runs(self, limit=200):
        return []


class FakeService:
    """A run service that records the order in which the runs happened."""

    def __init__(self, task_ids, failing=(), delay=0.0):
        self.settings = Settings.load()
        self._store = FakeStore(task_ids)
        self._failing = set(failing)
        self._delay = delay
        self.order: list[tuple[str, str]] = []
        self.kwargs: list[dict] = []

    def store(self):
        return self._store

    def create_run(self, task_id, **kwargs):
        self.order.append(("start", task_id))
        self.kwargs.append(kwargs)
        return {"run_id": f"R-{task_id}"}, True

    def wait(self, run_id, timeout=None):
        self.order.append(("end", run_id))
        if self._delay:
            time.sleep(self._delay)
        task_id = run_id[2:]
        if task_id in self._failing:
            return {"run_id": run_id, "status": "EXHAUSTED", "active": False,
                    "verification_status": "NOT_CHECKED", "stop_code": "max_steps_reached"}
        return {"run_id": run_id, "status": "SUCCEEDED", "active": False,
                "verification_status": "VERIFIED", "stop_code": None}


def wait_for_finish(queue: TaskQueue, timeout: float = 10.0) -> dict:
    """Wait until the queue is done: it drops its record when it ends."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = queue.status()
        if not state["running"] and (state["last"] or not state["items"]):
            return state
        time.sleep(0.02)
    raise AssertionError("the queue did not finish")


@pytest.fixture
def settings():
    settings = Settings.load()
    settings.policy.setdefault("task_queue", {})
    settings.policy["task_queue"].update({"enabled": True, "max_tasks": 20,
                                           "stop_on_failure": False, "timeout_per_task_s": 30})
    return settings


def test_the_queue_runs_the_tasks_one_after_another(settings):
    service = FakeService(["alpha", "beta", "gamma"])
    queue = TaskQueue(service, settings)
    queue.start(["alpha", "beta", "gamma"])
    state = wait_for_finish(queue)
    # The second run starts only after the first one finished.
    assert service.order == [("start", "alpha"), ("end", "R-alpha"),
                             ("start", "beta"), ("end", "R-beta"),
                             ("start", "gamma"), ("end", "R-gamma")]
    assert state["last"]["total"] == 3
    assert state["last"]["done"] == 3
    assert state["last"]["failed"] == 0


def test_a_failing_task_does_not_stop_the_queue_by_default(settings):
    service = FakeService(["alpha", "beta", "gamma"], failing=["beta"])
    queue = TaskQueue(service, settings)
    queue.start(["alpha", "beta", "gamma"])
    state = wait_for_finish(queue)
    # The task that failed does not stop the others.
    assert [name for _, name in service.order if _ == "start"] == ["alpha", "beta", "gamma"]
    assert state["last"] == {**state["last"], "total": 3, "done": 2, "failed": 1}


def test_a_failing_task_stops_the_queue_when_the_configuration_asks_for_it(settings):
    settings.policy["task_queue"]["stop_on_failure"] = True
    service = FakeService(["alpha", "beta", "gamma"], failing=["beta"])
    queue = TaskQueue(service, settings)
    queue.start(["alpha", "beta", "gamma"])
    state = wait_for_finish(queue)
    assert ("start", "gamma") not in service.order
    assert state["last"]["total"] == 3
    assert state["last"]["done"] == 1
    assert state["last"]["failed"] == 1


def test_the_queue_refuses_to_start_when_the_configuration_disables_it(settings):
    settings.policy["task_queue"]["enabled"] = False
    queue = TaskQueue(FakeService(["alpha"]), settings)
    with pytest.raises(InvalidArgument, match="disabled"):
        queue.start(["alpha"])


def test_the_queue_refuses_more_tasks_than_the_configuration_allows(settings):
    settings.policy["task_queue"]["max_tasks"] = 2
    queue = TaskQueue(FakeService(["a", "b", "c"]), settings)
    with pytest.raises(InvalidArgument, match="at most"):
        queue.start(["a", "b", "c"])


def test_the_queue_refuses_an_empty_list(settings):
    queue = TaskQueue(FakeService([]), settings)
    with pytest.raises(InvalidArgument, match="at least one task"):
        queue.start([])


def test_a_second_queue_is_refused_while_the_first_one_runs(settings):
    service = FakeService(["alpha"], delay=0.5)
    queue = TaskQueue(service, settings)
    queue.start(["alpha"])
    with pytest.raises(Conflict, match="already running"):
        queue.start(["alpha"])
    wait_for_finish(queue)


def test_the_queue_can_run_without_a_model(settings):
    """A trial run uses the harness's own backend: no model, no quota."""
    service = FakeService(["alpha"])
    queue = TaskQueue(service, settings)
    queue.start(["alpha"], mock=True)
    wait_for_finish(queue)
    assert service.kwargs[0]["mock"] is True


def test_the_record_is_dropped_when_the_queue_ends(settings):
    """A finished queue leaves nothing behind but its summary."""
    service = FakeService(["alpha", "beta"])
    queue = TaskQueue(service, settings)
    queue.start(["alpha", "beta"])
    state = wait_for_finish(queue)
    assert state["items"] == []
    assert state["current"] is None
    assert state["status"] == "idle"
    assert state["last"]["total"] == 2
    assert state["last"]["done"] == 2
    assert state["last"]["failed"] == 0


def test_the_record_can_be_cleared(settings):
    service = FakeService(["alpha"])
    queue = TaskQueue(service, settings)
    queue.start(["alpha"])
    wait_for_finish(queue)
    assert queue.status()["last"]
    queue.clear()
    assert queue.status()["last"] == {}
    assert queue.status()["items"] == []


def test_the_queue_survives_a_restart_as_a_summary(settings, tmp_path, monkeypatch):
    """A queue that was running when the console died cannot be resumed."""
    monkeypatch.setenv("CTF_HARNESS_HOME", str(tmp_path))
    settings = Settings.load()
    settings.policy.setdefault("task_queue", {})
    settings.policy["task_queue"].update({"enabled": True, "max_tasks": 20,
                                           "stop_on_failure": False, "timeout_per_task_s": 30})
    queue = TaskQueue(FakeService(["alpha"]), settings)
    queue.start(["alpha"])
    wait_for_finish(queue)
    # A new process reads the same file: the tasks are gone, the summary stays.
    other = TaskQueue(FakeService([]), settings)
    assert other.status()["items"] == []
    assert other.status()["last"]["total"] == 1
