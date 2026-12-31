"""localqueue.py — the task line in front of the one local model.

Several agents connect to this daemon at once (Claude Code, Antigravity/Gemini,
whatever else speaks MCP). They are parallel; the local model is not. One
llama.cpp process on one GPU serves one request at a time, and four agents
discovering that simultaneously is how you get four callers blocked on a socket
with no idea where they are in line.

So work for the local model is submitted rather than called: an agent enqueues a
task, gets an id back immediately, and goes on doing other things. A single
worker drains the line in order. That inverts the failure mode — instead of
agents queueing invisibly inside an HTTP request, the queue is a first-class
object they can list, poll, and cancel.

Two things follow from the daemon being long-lived and the clients not being:

**The store is on disk.** ``jobs.py`` keeps its registry in memory, which is
right for a job whose submitter is waiting on it — if the daemon restarts, that
caller is gone too. A scheduled task is the opposite: it outlives the session
that asked for it, so it has to survive a restart. Same reasoning as
``processes.json``.

**Tasks carry who asked.** With one client, "the queue" needed no attribution.
With several, the first question about a queued task is which agent put it
there, so ``submitted_by`` is recorded at submit time from the MCP session.

Scheduling is the same object with a ``run_after``: a task is not eligible until
its time arrives. That is deliberately not a second mechanism — a scheduled task
and a queued one differ by one timestamp, and one line means one place where
ordering, persistence and cancellation are implemented.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from .arquivos_json import substituir
from .segredos import proteger

logger = logging.getLogger("localqueue")

STORE_PATH = Path.home() / ".delegation_core" / "local_tasks.json"

#: Terminal states. A task in one of these is never claimed again.
DONE_STATES = ("done", "error", "cancelled")

#: Every state a task can be in: the ones above plus waiting (scheduled, queued) and running.
STATES = ("scheduled", "queued", "running") + DONE_STATES

#: How many finished tasks to keep. The line is a work queue, not a log — the
#: vault is where anything worth keeping ends up. Without a cap this file grows
#: without bound, and it is read whole on every claim.
KEEP_FINISHED = 200

_lock = threading.RLock()

_VAZIA = {"prompt": "", "system": "", "task": "default", "submitted_by": "unknown", "note": "", "created": "",
          "run_after": "", "started": None, "finished": None, "result": None, "error": None}


def _e_tarefa(t) -> bool:
    return (isinstance(t, dict) and isinstance(t.get("id"), str) and isinstance(t.get("status"), str)
            and all(isinstance(t.get(k) or "", str) for k in ("prompt", "created", "run_after")))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _instante(texto: str) -> datetime | None:
    """Um ISO-8601 como instante em UTC; sem fuso, e a hora local do daemon. None se nao le."""
    try:
        dt = datetime.fromisoformat(str(texto).strip())
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone(timezone.utc)


def _vencida(run_after: str, now: str) -> bool:
    # Comparar as strings errava o fuso: "07:50-03:00" (10:50 UTC) ficava antes de
    # "08:50+00:00" e rodava duas horas cedo. Registro antigo que nao se le segue
    # na comparacao de antes, para nao mudar de comportamento por baixo.
    a, b = _instante(run_after), _instante(now)
    if a is None or b is None:
        return run_after <= now
    return a <= b


#: O ultimo conteudo lido ou gravado, e a assinatura do arquivo que o produziu.
#: Medido em 06/10/2026 sem isto: com 545 tarefas (2 MB) cada `get` relia e
#: parseava o arquivo inteiro, 5,9 ms por chamada, e o coletor que consultava
#: 360 tarefas a cada 10 s passava dois segundos so lendo JSON.
_cache: tuple[tuple[str, int, int], list[dict]] | None = None


def _assinatura() -> tuple[str, int, int] | None:
    try:
        st = STORE_PATH.stat()
    except OSError:
        return None
    return (str(STORE_PATH), st.st_mtime_ns, st.st_size)


class LeituraNegada(OSError):
    """The store exists but could not be read now. Whoever writes stops here: a list built from a
    failed read would be written over the real queue (second review of fork PR 314)."""


def _nome_da_copia() -> Path:
    """Onde guardar o arquivo estragado. Uma copia por conteudo: a segunda corrupcao nao apaga a primeira."""
    dados, base = STORE_PATH.read_bytes(), STORE_PATH.with_suffix(".json.corrupt")
    for p in base.parent.glob(base.name + "*"):
        try:
            if p.read_bytes() == dados:
                return p
        except OSError:  # uma copia que nao se le nao pode impedir a copia nova
            continue
    return base if not base.exists() else base.with_name(f"{base.name}-{datetime.now():%Y%m%d-%H%M%S-%f}")


def _read(para_gravar: bool = False) -> list[dict]:
    """As tarefas do disco, como copias: quem chama pode mexer sem tocar no cache.

    Relida so quando o arquivo mudou por fora (outro processo, edicao a mao);
    o que este processo grava vai para o cache em `_write`.
    """
    global _cache
    assinatura = _assinatura()
    if assinatura is not None and _cache is not None and _cache[0] == assinatura:
        return [dict(t) for t in _cache[1]]
    try:
        with STORE_PATH.open(encoding="utf-8") as fh:
            data = json.load(fh)
        tarefas = [{**_VAZIA, **{k: v for k, v in t.items() if v is not None}} for t in data if _e_tarefa(t)] if isinstance(data, list) else []
        if not isinstance(data, list) or len(tarefas) != len(data):
            # Uma entrada estragada (edicao a mao) descartava a fila inteira, ou matava o worker. Ela sai, e o arquivo
            # como estava fica ao lado, porque a proxima gravacao nao a leva.
            logger.error("local task store has %s malformed entries; they are skipped, and the file as it was is kept "
                         "in %s", len(data) - len(tarefas) if isinstance(data, list) else "only",
                         f"{STORE_PATH.name}.corrupt*")
            try:
                destino = _nome_da_copia()
                if not destino.exists():
                    shutil.copy2(STORE_PATH, destino)
            except OSError as e:
                logger.warning("could not keep a copy of the local task store: %s", e)
        if assinatura is not None:
            _cache = (assinatura, tarefas)
        return [dict(t) for t in tarefas]
    except FileNotFoundError:
        _cache = None
        return []
    except ValueError as e:
        # A corrupt store (broken JSON, or bytes that are not UTF-8) must not take the
        # daemon down with it: the queue is an accessory to a server whose real job is
        # the vault. Move it aside so the next write starts clean and the damaged file
        # is still there to look at.
        logger.error("local task store corrupt (%s), starting a new one", e)
        _cache = None
        try:
            substituir(STORE_PATH, _nome_da_copia())
        except OSError:
            pass
        return []
    except OSError as e:
        # A read that failed is not a corrupt file (on Windows, another process or the
        # antivirus holding it): it stays where it is. Before, it went aside too, and
        # with the retry in substituir the move went through, emptying a healthy queue
        # (review of fork PR 314). The last copy read, if there is one.
        logger.warning("local task store not readable now (%s); keeping it", e)
        if para_gravar:
            raise LeituraNegada(f"local task store not readable now ({e}); nothing was written") from e
        return [dict(t) for t in _cache[1]] if _cache is not None else []


def _write(tasks: list[dict]) -> None:
    STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Atomic replace: the worker and the MCP tools write this file from different
    # threads, and a half-written store is indistinguishable from a corrupt one.
    tmp = STORE_PATH.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(tasks, fh, indent=2, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    try:
        substituir(tmp, STORE_PATH)
    except OSError:
        # Denied after the retries (Windows, a reader holding the store): the store is as it was,
        # and the .tmp does not stay behind (fifth review of fork PR 314).
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    global _cache
    assinatura = _assinatura()
    _cache = (assinatura, [dict(t) for t in tasks]) if assinatura is not None else None


def _prune(tasks: list[dict]) -> list[dict]:
    finished = [t for t in tasks if t["status"] in DONE_STATES]
    if len(finished) <= KEEP_FINISHED:
        return tasks
    drop = {t["id"] for t in sorted(finished, key=lambda t: t.get("finished") or "")[
        : len(finished) - KEEP_FINISHED
    ]}
    return [t for t in tasks if t["id"] not in drop]


def submit(prompt: str, system: str = "", task: str = "default",
           submitted_by: str = "unknown", run_after: str = "",
           note: str = "", cfg=None) -> dict:
    """Put a task in the line. Returns the stored record, including its id.

    `run_after` is an ISO-8601 timestamp, stored in UTC (without an offset it is
    the daemon's local time); until it passes the task is
    `scheduled` rather than `queued` and the worker skips it.
    """
    if not prompt.strip():
        raise ValueError("a task needs a prompt")
    if run_after:
        quando = _instante(run_after)
        if quando is None:
            # Antes ficava "scheduled" para sempre: "tomorrow 3am" nunca e <= um ISO.
            raise ValueError(f"run_after must be an ISO-8601 timestamp, got {run_after!r}")
        run_after = quando.isoformat()
    # A fila fica em texto claro no disco, como a nota: a credencial vai coberta (30/12/2026).
    prompt, system, note = (proteger(cfg, x or "")[0] for x in (prompt, system, note))

    record = {
        "id": uuid.uuid4().hex[:12],
        "status": "scheduled" if run_after else "queued",
        "prompt": prompt,
        "system": system,
        "task": task,
        "submitted_by": submitted_by,
        "note": note,
        "created": _now(),
        "run_after": run_after,
        "started": None,
        "finished": None,
        "result": None,
        "error": None,
    }
    with _lock:
        tasks = _read(para_gravar=True)
        tasks.append(record)
        _write(_prune(tasks))
    logger.info("queued local task %s from %s (%s)", record["id"], submitted_by, task)
    return record


def get(task_id: str) -> dict | None:
    with _lock:
        for t in _read():
            if t["id"] == task_id:
                return t
    return None


def list_tasks(status: str = "", limit: int = 50) -> list[dict]:
    """Newest first. `status` filters; "" returns everything."""
    with _lock:
        tasks = _read()
    if status:
        tasks = [t for t in tasks if t["status"] == status]
    return sorted(tasks, key=lambda t: t["created"], reverse=True)[:limit]


def resumida(t: dict, teto: int = 300) -> dict:
    """A tarefa para uma lista: os textos longos cortados, com o tamanho deles. Inteira, so por `get`."""
    r = dict(t)
    for k in ("prompt", "system", "result", "error"):
        v = r.get(k)
        if isinstance(v, str) and len(v) > teto:
            r[k], r[f"{k}_chars"] = v[:teto] + " [...]", len(v)
    return r


def cancel(task_id: str) -> dict | None:
    """Cancel a task that has not started. A running one is left alone.

    Interrupting mid-generation would mean killing the llama.cpp process, which
    is shared with every other queued task — the cure is worse than the wait.
    """
    with _lock:
        tasks = _read(para_gravar=True)
        for t in tasks:
            if t["id"] != task_id:
                continue
            if t["status"] in DONE_STATES or t["status"] == "running":
                return t
            t["status"] = "cancelled"
            t["finished"] = _now()
            _write(tasks)
            return t
    return None


def claim_next(now: str = "") -> dict | None:
    """Take the oldest runnable task and mark it running, atomically.

    Claiming and marking are one critical section on purpose: two workers (or a
    worker and a restarted worker) that both read before either writes would
    both run the same task against the same single-slot model.
    """
    now = now or _now()
    with _lock:
        try:
            tasks = _read(para_gravar=True)
        except LeituraNegada:
            return None  # the worker tries again on its next poll
        promovidas = 0
        for t in sorted(tasks, key=lambda t: t["created"]):
            if t["status"] == "scheduled" and t["run_after"] and _vencida(t["run_after"], now):
                t["status"] = "queued"
                promovidas += 1
            if t["status"] != "queued":
                continue
            t["status"] = "running"
            t["started"] = _now()
            _write(tasks)
            return dict(t)
        # Persist any scheduled -> queued promotions even when nothing was
        # claimed, so a listing reflects what the worker already knows. ONLY
        # then: the idle worker calls this every 2 s, and rewriting the whole
        # store with fsync on every call was 43.200 rewrites a day of nothing.
        if promovidas:
            _write(tasks)
    return None


def finish(task_id: str, result: str = "", error: str = "", cfg=None) -> dict | None:
    """Move a task to a terminal state.

    A task that produced nothing is an ERROR, not a completed task. This is not
    a nicety: ten queued code reviews once came back `status: "done"`,
    `result: null`, `error: null`, and the only way to notice was to count the
    characters in every result by hand. `done` has to mean the submitter can
    read the answer off the record, or polling for `done` tells them nothing.

    The empty case is real and has a known cause — see
    `Config.llama_enable_thinking` — so the message names it rather than
    reporting a bare "empty result".
    """
    with _lock:
        # A denied read raises LeituraNegada: the worker keeps the answer and calls again.
        tasks = _read(para_gravar=True)
        for t in tasks:
            if t["id"] != task_id:
                continue
            if not error and not (result or "").strip():
                error = ("the model returned an empty answer — most likely the "
                         "token budget went to the reasoning channel "
                         "(see llama_enable_thinking)")
            t["status"] = "error" if error else "done"
            t["result"] = proteger(cfg, result)[0] if result else None
            t["error"] = proteger(cfg, error)[0] if error else None
            t["finished"] = _now()
            _write(_prune(tasks))
            return dict(t)
    return None


def requeue_orphans() -> int:
    """Return tasks left `running` by a dead daemon to the line.

    A restart kills the worker mid-task, and the record on disk still says
    running — nothing will ever finish it, and it blocks nothing, so it would
    simply sit there looking active forever. Called once at startup.
    """
    with _lock:
        try:
            tasks = _read(para_gravar=True)
        except LeituraNegada as e:
            logger.error("interrupted tasks not requeued: %s", e)
            return 0
        orphans = [t for t in tasks if t["status"] == "running"]
        for t in orphans:
            t["status"] = "queued"
            t["started"] = None
        if orphans:
            _write(tasks)
    if orphans:
        logger.info("returned %d interrupted task(s) to the queue", len(orphans))
    return len(orphans)


def stats() -> dict:
    with _lock:
        tasks = _read()
    counts: dict[str, int] = {}
    for t in tasks:
        counts[t["status"]] = counts.get(t["status"], 0) + 1
    return {"total": len(tasks), "by_status": counts}
