"""The worker that drains the local task line.

The engine is faked here on purpose — these tests are about scheduling and
lifecycle, not about llama.cpp. What they pin is that work reaches the model one
at a time, that `force_local` is actually passed (without it, agent mode returns
an extractive summary and the task silently does nothing), and that a failure
still lands in a terminal state.
"""

import threading
import time

import pytest

from delegation_core import localqueue
from delegation_core.localworker import LocalTaskWorker


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(localqueue, "STORE_PATH", tmp_path / "local_tasks.json")


class FakeEngine:
    """Records how it was called and how many callers were inside at once."""

    def __init__(self, delay=0.05, fail=False):
        self.calls = []
        self.delay = delay
        self.fail = fail
        self.concurrent = 0
        self.max_concurrent = 0
        self._lock = threading.Lock()

    async def invoke(self, prompt, system="", task="default", force_local=False, **kw):
        with self._lock:
            self.concurrent += 1
            self.max_concurrent = max(self.max_concurrent, self.concurrent)
        try:
            self.calls.append({"prompt": prompt, "system": system,
                               "task": task, "force_local": force_local})
            time.sleep(self.delay)
            if self.fail:
                raise RuntimeError("llama.cpp is not answering")
            return f"answer to {prompt}"
        finally:
            with self._lock:
                self.concurrent -= 1

    async def aclose(self):
        pass


def _drain(worker, predicate, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_runs_a_queued_task_and_stores_the_result():
    engine = FakeEngine()
    t = localqueue.submit("summarise the vault", system="be terse", task="synthesize")
    worker = LocalTaskWorker(engine, poll_seconds=0.01)
    worker.start()
    try:
        assert _drain(worker, lambda: localqueue.get(t["id"])["status"] == "done")
    finally:
        worker.stop()

    record = localqueue.get(t["id"])
    assert record["result"] == "answer to summarise the vault"
    assert engine.calls[0]["system"] == "be terse"
    assert engine.calls[0]["task"] == "synthesize"


def test_forces_the_local_model():
    """Without force_local, agent mode answers with an extractive fallback — the
    task would report done having never reached the model it was queued for."""
    engine = FakeEngine()
    localqueue.submit("run this locally")
    worker = LocalTaskWorker(engine, poll_seconds=0.01)
    worker.start()
    try:
        assert _drain(worker, lambda: len(engine.calls) == 1)
    finally:
        worker.stop()
    assert engine.calls[0]["force_local"] is True


def test_tasks_run_one_at_a_time():
    """The reason the queue exists: one model, one slot."""
    engine = FakeEngine(delay=0.05)
    for i in range(4):
        localqueue.submit(f"task {i}")
    worker = LocalTaskWorker(engine, poll_seconds=0.01)
    worker.start()
    try:
        assert _drain(worker, lambda: len(engine.calls) == 4, timeout=10)
    finally:
        worker.stop()
    assert engine.max_concurrent == 1


def test_tasks_run_in_submission_order():
    engine = FakeEngine(delay=0.01)
    ids = [localqueue.submit(f"task {i}")["id"] for i in range(3)]
    worker = LocalTaskWorker(engine, poll_seconds=0.01)
    worker.start()
    try:
        assert _drain(worker, lambda: len(engine.calls) == 3, timeout=10)
    finally:
        worker.stop()
    assert [c["prompt"] for c in engine.calls] == ["task 0", "task 1", "task 2"]


def test_a_failing_task_reaches_a_terminal_state():
    """Left `running`, it would be requeued by the next restart straight back
    into the same failure."""
    engine = FakeEngine(fail=True)
    t = localqueue.submit("this will fail")
    worker = LocalTaskWorker(engine, poll_seconds=0.01)
    worker.start()
    try:
        assert _drain(worker, lambda: localqueue.get(t["id"])["status"] == "error")
    finally:
        worker.stop()
    assert "llama.cpp is not answering" in localqueue.get(t["id"])["error"]


def test_scheduled_task_is_left_alone_until_due():
    engine = FakeEngine()
    t = localqueue.submit("much later", run_after="2999-01-01T00:00:00+00:00")
    worker = LocalTaskWorker(engine, poll_seconds=0.01)
    worker.start()
    try:
        time.sleep(0.2)
    finally:
        worker.stop()
    assert engine.calls == []
    assert localqueue.get(t["id"])["status"] == "scheduled"


def test_start_requeues_tasks_orphaned_by_a_restart():
    engine = FakeEngine()
    t = localqueue.submit("interrupted")
    localqueue.claim_next()          # simulate the previous daemon dying mid-task
    assert localqueue.get(t["id"])["status"] == "running"

    worker = LocalTaskWorker(engine, poll_seconds=0.01)
    worker.start()
    try:
        assert _drain(worker, lambda: localqueue.get(t["id"])["status"] == "done")
    finally:
        worker.stop()


def test_stop_is_prompt_when_idle(monkeypatch):
    """Idle waiting uses Event.wait, not sleep, so shutdown is not held hostage
    to a full poll interval.

    The stop waits until the worker has found the queue empty. Before 2026-12-13
    it came right after start(), and the thread usually saw the stop flag before
    its first poll: the test passed with the idle wait swapped for a 30 s sleep."""
    idle = threading.Event()

    def empty_queue():
        idle.set()
        return None

    monkeypatch.setattr(localqueue, "claim_next", empty_queue)
    worker = LocalTaskWorker(FakeEngine(), poll_seconds=30)
    worker.start()
    assert idle.wait(10)
    worker.stop(timeout=5)
    # `running` is the thread itself: a worker asleep in a 30 s poll is still
    # alive after the 5 s join, so this holds without timing the wall clock.
    assert not worker.running


class FakeCfg:
    def __init__(self, agent_mode=True):
        self.is_agent_mode = agent_mode
        self.local_idle_shutdown_sec = 300


class UnloadableEngine(FakeEngine):
    """FakeEngine that also models the loaded/unloaded state of llama.cpp."""

    def __init__(self, agent_mode=True, healthy=True, **kw):
        super().__init__(**kw)
        self.cfg = FakeCfg(agent_mode)
        self.healthy = healthy
        self.shutdowns = 0

    def _is_healthy(self):
        return self.healthy

    def _shutdown(self):
        self.shutdowns += 1
        self.healthy = False


def test_idle_model_is_unloaded_after_the_line_drains():
    """One task otherwise pins ~11.5 GiB until the daemon restarts."""
    engine = UnloadableEngine()
    localqueue.submit("wake the model")
    worker = LocalTaskWorker(engine, poll_seconds=0.01, idle_shutdown_sec=0.05)
    worker.start()
    try:
        assert _drain(worker, lambda: engine.shutdowns == 1, timeout=5)
    finally:
        worker.stop()
    assert engine.healthy is False


def test_model_is_not_unloaded_before_the_idle_period():
    engine = UnloadableEngine()
    localqueue.submit("still warm")
    worker = LocalTaskWorker(engine, poll_seconds=0.01, idle_shutdown_sec=30)
    worker.start()
    try:
        assert _drain(worker, lambda: len(engine.calls) == 1)
        time.sleep(0.2)
    finally:
        worker.stop()
    assert engine.shutdowns == 0


def test_local_mode_keeps_its_model_loaded():
    """In local/hybrid mode the model serves every other caller too — unloading
    it under them buys an idle minute and costs a cold start."""
    engine = UnloadableEngine(agent_mode=False)
    localqueue.submit("shared model")
    worker = LocalTaskWorker(engine, poll_seconds=0.01, idle_shutdown_sec=0.05)
    worker.start()
    try:
        assert _drain(worker, lambda: len(engine.calls) == 1)
        time.sleep(0.3)
    finally:
        worker.stop()
    assert engine.shutdowns == 0


def test_zero_disables_the_unload():
    engine = UnloadableEngine()
    localqueue.submit("keep it loaded")
    worker = LocalTaskWorker(engine, poll_seconds=0.01, idle_shutdown_sec=0)
    worker.start()
    try:
        assert _drain(worker, lambda: len(engine.calls) == 1)
        time.sleep(0.3)
    finally:
        worker.stop()
    assert engine.shutdowns == 0


def test_unload_is_not_attempted_when_nothing_is_loaded():
    """An idle worker that never ran a task must not poke a model that was
    never started — and must not spin calling _shutdown every poll."""
    engine = UnloadableEngine(healthy=False)
    worker = LocalTaskWorker(engine, poll_seconds=0.01, idle_shutdown_sec=0.01)
    worker.start()
    try:
        time.sleep(0.2)
    finally:
        worker.stop()
    assert engine.shutdowns == 0


def test_an_answer_whose_finish_is_denied_is_kept_and_written_later(monkeypatch):
    """Third review of fork PR 314: with the store read denied when the answer arrived, the answer was lost and
    the task stayed running until a restart ran it again. Now it waits in the worker and goes in later."""
    engine = FakeEngine()
    t = localqueue.submit("keep the answer")
    real = localqueue.finish
    denials = {"n": 3}

    def flaky(task_id, **kw):
        if denials["n"]:
            denials["n"] -= 1
            raise localqueue.LeituraNegada("denied (fake)")
        return real(task_id, **kw)
    monkeypatch.setattr(localqueue, "finish", flaky)
    worker = LocalTaskWorker(engine, poll_seconds=0.01)
    worker.start()
    try:
        assert _drain(worker, lambda: localqueue.get(t["id"])["status"] == "done")
        assert worker.running
    finally:
        worker.stop()
    assert localqueue.get(t["id"])["result"] == "answer to keep the answer"
    assert len(engine.calls) == 1
    assert denials["n"] == 0 and worker._pendentes == []


def test_a_denied_replace_in_claim_or_requeue_does_not_end_the_worker(monkeypatch):
    """Fourth review of fork PR 314: the replace inside claim_next (and requeue_orphans, at start) can still raise
    after its retries; nothing caught it in _run, and the thread ended with the queue and the kept answers."""
    engine = FakeEngine()
    t = localqueue.submit("still runs")
    real_claim = localqueue.claim_next
    denials = {"claim": 2}

    def flaky_claim(*a, **k):
        if denials["claim"]:
            denials["claim"] -= 1
            raise PermissionError(13, "denied (fake)")
        return real_claim(*a, **k)

    def denied_requeue():
        raise PermissionError(13, "denied (fake)")
    monkeypatch.setattr(localqueue, "claim_next", flaky_claim)
    monkeypatch.setattr(localqueue, "requeue_orphans", denied_requeue)
    worker = LocalTaskWorker(engine, poll_seconds=0.01)
    worker.start()
    try:
        assert _drain(worker, lambda: localqueue.get(t["id"])["status"] == "done")
        assert worker.running
    finally:
        worker.stop()
    assert denials["claim"] == 0


def test_a_kept_answer_is_written_when_the_worker_stops(monkeypatch):
    """Sixth review of fork PR 314: an answer still in _pendentes was dropped without a word on stop, and the
    next start ran the task again. Now stop tries once more; here the store is readable again by then."""
    engine = FakeEngine()
    t = localqueue.submit("written on stop")
    real = localqueue.finish
    state = {"deny": True, "calls": 0}

    def flaky(task_id, **kw):
        state["calls"] += 1
        if state["deny"]:
            raise localqueue.LeituraNegada("denied (fake)")
        return real(task_id, **kw)
    monkeypatch.setattr(localqueue, "finish", flaky)
    worker = LocalTaskWorker(engine, poll_seconds=60)   # no second poll before stop
    worker.start()
    try:
        # the denied finish, then the denied retry at the top of the loop: the worker now waits its poll
        assert _drain(worker, lambda: state["calls"] >= 2)
        assert localqueue.get(t["id"])["status"] == "running"
        state["deny"] = False
    finally:
        worker.stop()
    assert localqueue.get(t["id"])["status"] == "done"
    assert worker._pendentes == []

