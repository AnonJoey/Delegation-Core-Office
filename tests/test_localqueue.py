"""The local task line: several agents in, one model out.

What matters here is not that a list round-trips, but the three properties the
queue exists to provide — that a task survives the daemon that accepted it, that
two claimants can never take the same task, and that a restart cannot strand one
as permanently `running`.
"""

import json
import threading

import pytest

from delegation_core import localqueue


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(localqueue, "STORE_PATH", tmp_path / "local_tasks.json")
    return tmp_path / "local_tasks.json"


def test_submitted_task_is_queued_and_attributed():
    t = localqueue.submit("summarise this", submitted_by="antigravity")
    assert t["status"] == "queued"
    assert t["submitted_by"] == "antigravity"
    assert localqueue.get(t["id"])["prompt"] == "summarise this"


def test_survives_a_restart(store):
    """The point of a file-backed store: jobs.py's in-memory registry cannot do
    this, which is why a scheduled task could not live there."""
    t = localqueue.submit("outlives the session")
    assert store.exists()
    assert json.loads(store.read_text())[0]["id"] == t["id"]
    # A "restart" is just another reader of the same file.
    assert localqueue.get(t["id"])["prompt"] == "outlives the session"


def test_empty_prompt_is_rejected():
    with pytest.raises(ValueError):
        localqueue.submit("   ")


def test_claim_is_fifo_and_marks_running():
    first = localqueue.submit("one")
    localqueue.submit("two")
    claimed = localqueue.claim_next()
    assert claimed["id"] == first["id"]
    assert claimed["status"] == "running"
    assert localqueue.get(first["id"])["started"] is not None


def test_a_task_is_claimed_exactly_once_under_concurrency():
    """The property the whole design rests on. Two threads racing for one slot
    must not both get work — there is one model behind this."""
    localqueue.submit("only one of you")
    claims = []
    barrier = threading.Barrier(8)

    def grab():
        barrier.wait()
        got = localqueue.claim_next()
        if got:
            claims.append(got["id"])

    threads = [threading.Thread(target=grab) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(claims) == 1


def test_scheduled_task_is_not_claimed_before_its_time():
    localqueue.submit("later", run_after="2999-01-01T00:00:00+00:00")
    assert localqueue.claim_next() is None


def test_scheduled_task_becomes_claimable_once_due():
    t = localqueue.submit("soon", run_after="2000-01-01T00:00:00+00:00")
    assert t["status"] == "scheduled"
    claimed = localqueue.claim_next()
    assert claimed is not None and claimed["id"] == t["id"]


def test_finish_records_result_and_error_separately():
    a = localqueue.submit("a")
    b = localqueue.submit("b")
    localqueue.claim_next()
    localqueue.finish(a["id"], result="the answer")
    localqueue.claim_next()
    localqueue.finish(b["id"], error="ValueError: nope")

    assert localqueue.get(a["id"])["status"] == "done"
    assert localqueue.get(a["id"])["result"] == "the answer"
    assert localqueue.get(b["id"])["status"] == "error"
    assert localqueue.get(b["id"])["error"] == "ValueError: nope"


def test_cancel_only_applies_before_it_starts():
    t = localqueue.submit("cancel me")
    assert localqueue.cancel(t["id"])["status"] == "cancelled"
    assert localqueue.claim_next() is None

    running = localqueue.submit("already going")
    localqueue.claim_next()
    # Cancelling a running task would mean killing a process shared with every
    # other queued task, so it is refused rather than pretended.
    assert localqueue.cancel(running["id"])["status"] == "running"


def test_restart_returns_interrupted_tasks_to_the_line():
    t = localqueue.submit("interrupted by a restart")
    localqueue.claim_next()
    assert localqueue.get(t["id"])["status"] == "running"

    assert localqueue.requeue_orphans() == 1
    back = localqueue.get(t["id"])
    assert back["status"] == "queued"
    assert back["started"] is None


def test_finished_tasks_are_pruned_to_a_bound(monkeypatch):
    monkeypatch.setattr(localqueue, "KEEP_FINISHED", 3)
    for i in range(6):
        t = localqueue.submit(f"task {i}")
        localqueue.claim_next()
        localqueue.finish(t["id"], result="ok")
    assert len(localqueue.list_tasks(status="done")) == 3
    # A queued task is never pruned, however old the line gets.
    live = localqueue.submit("still waiting")
    for i in range(4):
        t = localqueue.submit(f"more {i}")
        localqueue.claim_next()
        localqueue.finish(t["id"], result="ok")
    assert localqueue.get(live["id"]) is not None


def test_corrupt_store_is_set_aside_not_fatal(store):
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text("{ this is not json")
    assert localqueue.list_tasks() == []
    assert store.with_suffix(".json.corrupt").exists()
    # And the queue keeps working afterwards.
    assert localqueue.submit("after the damage")["status"] == "queued"


def test_store_that_is_not_utf8_is_set_aside_not_fatal(store):
    store.write_bytes(b"\xff\xfe not utf-8")
    assert localqueue.list_tasks() == []
    assert store.with_suffix(".json.corrupt").exists()


def test_a_read_that_fails_does_not_set_a_healthy_store_aside(store, monkeypatch):
    """On Windows the open can be denied for a moment (another process or the antivirus holding the
    file). Before, that also moved the store to .json.corrupt, and with the retry in substituir the
    move went through: the queue emptied (review of fork PR 314)."""
    from pathlib import Path
    localqueue.submit("keep me")
    assert len(localqueue.list_tasks()) == 1
    localqueue._cache = None
    real_open = Path.open

    def denied(self, *a, **k):
        if self == localqueue.STORE_PATH:
            raise PermissionError(13, "denied (fake)")
        return real_open(self, *a, **k)
    with monkeypatch.context() as m:
        m.setattr(Path, "open", denied)
        assert localqueue.list_tasks() == []
        assert not store.with_suffix(".json.corrupt").exists()
    assert [t["prompt"] for t in localqueue.list_tasks()] == ["keep me"]


def _read_denied(m):
    from pathlib import Path
    real_open = Path.open

    def denied(self, *a, **k):
        if self == localqueue.STORE_PATH:
            raise PermissionError(13, "denied (fake)")
        return real_open(self, *a, **k)
    m.setattr(Path, "open", denied)


def test_writers_never_write_a_list_built_from_a_failed_read(store, monkeypatch):
    """With nothing cached (a daemon that just started), a denied read used to return [] and submit
    wrote [new] over the real queue (second review of fork PR 314). Now the writers stop."""
    first = localqueue.submit("keep me")
    localqueue._cache = None
    with monkeypatch.context() as m:
        _read_denied(m)
        with pytest.raises(OSError):
            localqueue.submit("new")
        with pytest.raises(OSError):
            localqueue.cancel(first["id"])
        assert localqueue.claim_next() is None          # the worker tries again on its next poll
        with pytest.raises(OSError):                     # the worker keeps the answer
            localqueue.finish(first["id"], result="x")
        assert localqueue.requeue_orphans() == 0
    tasks = localqueue.list_tasks()
    assert [(t["prompt"], t["status"]) for t in tasks] == [("keep me", "queued")]


def test_a_denied_replace_keeps_the_store_and_leaves_no_tmp(store, monkeypatch):
    """Fifth review of fork PR 314: the replace in _write denied after its retries left local_tasks.json.tmp."""
    localqueue.submit("keep me")

    def denied(origem, alvo):
        raise PermissionError(13, "denied (fake)")
    with monkeypatch.context() as m:
        m.setattr(localqueue, "substituir", denied)
        with pytest.raises(OSError):
            localqueue.submit("new")
    assert not store.with_suffix(".json.tmp").exists()
    assert [t["prompt"] for t in localqueue.list_tasks()] == ["keep me"]


def test_stats_counts_by_status():
    localqueue.submit("q1")
    done = localqueue.submit("q2")
    localqueue.claim_next()
    localqueue.claim_next()
    localqueue.finish(done["id"], result="ok")
    s = localqueue.stats()
    assert s["total"] == 2
    assert s["by_status"]["done"] == 1


# ── custo por chamada (06/10/2026) ───────────────────────────────────────────

def test_worker_ocioso_nao_regrava_o_arquivo():
    """claim_next sem nada para rodar era um rewrite+fsync do arquivo inteiro a cada 2 s."""
    localqueue.submit("p", run_after="2999-01-01T00:00:00+00:00")
    antes = localqueue.STORE_PATH.stat().st_mtime_ns
    gravacoes = []
    original = localqueue._write
    localqueue._write = lambda t: (gravacoes.append(1), original(t))
    try:
        for _ in range(5):
            assert localqueue.claim_next() is None
    finally:
        localqueue._write = original
    assert gravacoes == [] and localqueue.STORE_PATH.stat().st_mtime_ns == antes


def test_promocao_de_agendada_ainda_e_gravada():
    t = localqueue.submit("p", run_after="2000-01-01T00:00:00+00:00")
    assert localqueue.claim_next()["id"] == t["id"]
    assert localqueue.get(t["id"])["status"] == "running"


def test_mudanca_feita_por_outro_processo_aparece():
    import json
    import os
    t = localqueue.submit("p")
    assert localqueue.get(t["id"])["status"] == "queued"
    dados = json.loads(localqueue.STORE_PATH.read_text())
    dados[0]["status"] = "cancelled"
    localqueue.STORE_PATH.write_text(json.dumps(dados))
    st = localqueue.STORE_PATH.stat()
    os.utime(localqueue.STORE_PATH, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert localqueue.get(t["id"])["status"] == "cancelled"


def test_quem_chama_nao_mexe_no_cache():
    t = localqueue.submit("p")
    localqueue.get(t["id"])["status"] = "estragado"
    localqueue.list_tasks()[0]["prompt"] = "estragado"
    assert localqueue.get(t["id"])["status"] == "queued"
    assert localqueue.get(t["id"])["prompt"] == "p"
