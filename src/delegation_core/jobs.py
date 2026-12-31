"""
jobs.py — In-process background job store.

Any module can submit a blocking function as a daemon thread and get a job_id
back immediately. The server polls status via task_status().

Job IDs are in-memory only — they do not survive a server restart.

Completed run times ARE persisted, per task name, so task_status() can tell a
caller how long this kind of job usually takes. A calling agent otherwise has
only elapsed_seconds to go on and has no way to distinguish "started 20s ago,
will take 8 minutes" from "nearly done" — in practice that means polling every
30s through a 7-minute build, or abandoning the tool and watching the output
directory from a shell instead.
"""

import json
import logging
import os
import statistics
import threading
import uuid
from datetime import datetime
from pathlib import Path
from .arquivos_json import substituir

logger = logging.getLogger("jobs")

_jobs: dict = {}
_lock = threading.Lock()

# When this process's job store came up. A job_id that is absent is either a
# typo or a casualty of a restart, and those want opposite responses from the
# caller — this is the one fact that separates them: submit a job, get an id
# back, and if the store is younger than the id you are holding, the daemon
# restarted underneath you and the work's outcome is unknown, not failed.
STARTED_AT = datetime.now()

# Rolling history of completed durations per task name. Small and advisory —
# a corrupt or missing file just means callers get no hint, never an error.
_DURATIONS_PATH = Path.home() / ".delegation_core" / "job_durations.json"
_DURATIONS_KEEP = 10

# The durations file is read-modify-written by whichever job thread happens to
# finish, and jobs.submit hands every task its own daemon thread. Two finishing
# together both read the old file, both append their own entry, and the second
# write erases the first — the classic lost update, on a file whose whole job is
# to accumulate a history.
#
# `_lock` above guards the in-memory `_jobs` dict and nothing else, so it is not
# this lock. A separate one keeps the two concerns apart: a slow disk write must
# not block a status poll.
#
# localqueue.py, which stores the same kind of thing, already does both halves
# of this correctly (an RLock plus tmp+fsync+os.replace). This module was the
# one JSON store in the project with neither.
_durations_lock = threading.Lock()


def _load_durations() -> dict:
    try:
        data = json.loads(_DURATIONS_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except Exception as e:
        # Advisory data: a corrupt file must not raise. But it must not vanish
        # silently either — before this, a truncated write turned into "no
        # history" for every task at once, and the only symptom was task_status
        # quietly dropping check_again_in_seconds from its answers.
        logger.warning("job duration history unreadable (%s) — starting empty", e)
        return {}
    return data if isinstance(data, dict) else {}


def _record_duration(task_name: str, seconds: float) -> None:
    try:
        with _durations_lock:
            data = _load_durations()
            history = [s for s in data.get(task_name, []) if isinstance(s, (int, float))]
            history.append(round(seconds, 1))
            data[task_name] = history[-_DURATIONS_KEEP:]
            _DURATIONS_PATH.parent.mkdir(parents=True, exist_ok=True)
            # Atomic, for the same reason localqueue is: write_text truncates
            # the real file first, so a crash or a full disk mid-write leaves a
            # half-written store that is indistinguishable from a corrupt one,
            # and _load_durations then reads it as "no history at all".
            tmp = _DURATIONS_PATH.with_suffix(".json.tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            substituir(tmp, _DURATIONS_PATH)
    except Exception as e:  # advisory only — never fail a job over telemetry
        logger.debug("Could not record duration for %s: %s", task_name, e)


#: Ratio between the slowest and fastest recorded run above which this task's
#: history is treated as covering work of more than one size, and the median
#: stops being a usable prediction. An order of magnitude, deliberately not
#: tighter: 5.7s against 1.7s is the same job on a quiet and a busy disk, while
#: 642.3s against 1.7s is not the same job at all.
_SPREAD_IS_WIDE = 10.0


def typical_seconds(task_name: str) -> float | None:
    """Median run time of this task's last completed runs, or None if unknown."""
    history = _load_durations().get(task_name) or []
    history = [s for s in history if isinstance(s, (int, float))]
    return round(statistics.median(history), 1) if history else None


def duration_hint(task_name: str) -> dict | None:
    """What this task's history can honestly say about how long it will take.

    `typical_seconds` alone answers a question the history often cannot support.
    Measured on this machine on 2026-09-03, the stored runs were::

        vault_reindex [3.5, 1.9, 2.9, 1.7, 2.1, 5.4, 5.7, 642.3, 2.9, 69.8]
        ingest_folder [2.0, 1.1, 1.5, 238.8, 1168.3, 84.7, 5.6, 24.1, 2241.0, 13.1]
        graph_build   [21.3, 16.8, 224.4, 177.4, 297.3, 141.2, 565.4, 15.4]

    None of the three is one distribution. They are two: a small job and a large
    one sharing a task name. The median of the mixture described neither — a
    reindex started while writing this reported ``typical_seconds: 3.2`` and ran
    for 178.4s, a 56x miss, and the advice that came with it was to check back in
    30 seconds.

    So the hint carries the spread as well as the middle, and says outright when
    the two ends are far enough apart that the middle predicts nothing. A caller
    that is told "between 1.7s and 642.3s" knows to wait long and check rarely;
    a caller told "3.2s" does not, and spends its turns finding out.

    Returns None when there is no history at all — the same silence
    `typical_seconds` keeps, for the same reason.
    """
    history = [s for s in (_load_durations().get(task_name) or [])
               if isinstance(s, (int, float))]
    if not history:
        return None
    fastest, slowest = min(history), max(history)
    # A zero or negative fastest would make the ratio meaningless (or raise);
    # a run that fast carries no information about the spread either way.
    wide = fastest > 0 and (slowest / fastest) >= _SPREAD_IS_WIDE
    return {
        "typical_seconds": round(statistics.median(history), 1),
        "fastest_seconds": round(fastest, 1),
        "slowest_seconds": round(slowest, 1),
        "runs_recorded": len(history),
        "spread_is_wide": wide,
    }


#: Never advise a poll sooner than this: below it the caller spends a turn per
#: answer for no new information.
_MIN_POLL_WAIT = 30
#: Never advise a wait longer than this, however long the job has run. A job
#: that has outlived every recorded run is also the one most likely to be stuck,
#: and an hour of silence is too long to notice that.
_MAX_POLL_WAIT = 600


def next_check_seconds(hint: dict, elapsed: float) -> int:
    """How long to wait before polling this job again.

    The rule this replaces was ``max(int(typical - elapsed) + 5, 30)``, which
    aims at the median and then, once the job outlives it, floors at a flat 30s
    beat that never grows. That is the exact behaviour jobs.py's own module
    docstring says this feature exists to remove: "polling every 30s through a
    7-minute build".

    Three regimes, in order:

    * **Before the expected finish** — aim just past it, as before.
    * **Past the median but inside the slowest run on record** — the job is not
      late, it is one of the big ones; aim just past *that* instead.
    * **Past everything ever recorded** — nothing in the history describes this
      run any more, so stop pretending to predict and back off geometrically
      (half the elapsed time), capped, so a job that runs all night is polled a
      handful of times rather than a hundred.
    """
    typical = hint["typical_seconds"]
    slowest = hint["slowest_seconds"]
    if elapsed < typical:
        return max(int(typical - elapsed) + 5, _MIN_POLL_WAIT)
    if elapsed < slowest:
        return max(int(slowest - elapsed) + 5, _MIN_POLL_WAIT)
    return min(max(int(elapsed / 2), _MIN_POLL_WAIT), _MAX_POLL_WAIT)


#: Tarefas das quais NAO pode haver duas rodando ao mesmo tempo, com o motivo.
#:
#: Todas escrevem o indice do vault (ou o registro de ingestao), e duas rodando
#: juntas pisam no mesmo dado. Mas `ingest_folder` e particionada por argumento
#: (a pasta): pedidos com a MESMA pasta se juntam, e pedidos com pastas
#: diferentes esperam a vez em `queued` (ver `submit`). Juntar sem olhar os
#: argumentos fez o segundo de dois ingests seguidos sumir em 05/10/2026. A concorrencia nao e hipotetica, vem dos hooks de sessao (o de
#: fim dispara `reindex`, o de inicio dispara `maintain`), e ate 26/09/2026
#: `submit` abria uma thread nova sem olhar se ja havia uma igual.
#:
#: A regra sobre ingestao existia como instrucao humana, "nunca rode duas
#: ingestoes ao mesmo tempo", adotada em 31/08 depois que duas corridas
#: apagaram as entradas de Soteria e Pessoal do registro. Instrucao que depende
#: de alguem lembrar nao e defesa, como o `conftest.py` desta suite ja provou.
TAREFAS_EXCLUSIVAS = frozenset({
    "vault_reindex",       # reescreve o estado do indice do vault todo
    "run_maintenance",     # classifica, funde e religa o inbox inteiro
    "ingest_folder",       # o defeito de 31/08, mecanizado em vez de instruido
    "ingest_configured",   # todas as fontes declaradas de uma vez (PR#2)
})
#: `ingest_configured` entrou com o PR #2 (29/09/2026). Ate la ficava
#: fora de proposito, porque exclusividade para tarefa que ninguem submete e
#: protecao dada a ninguem, e o teste que confere os nomes contra o server.py
#: derrubaria a entrada. Sem argumento ela ingere TODAS as fontes, entao duas
#: juntas sao o mesmo trabalho duas vezes sobre o mesmo registro.
#: A reconstrucao do indice (recuperacao.py) roda como `vault_reindex:reconstrucao`,
#: na familia do reindex, e por isso nao precisa de nome proprio aqui.

#: FORA da lista, de proposito, porque sao particionadas por argumento e duas
#: pedidos diferentes sao trabalho diferente e legitimo:
#:
#: - `graph_build`: um grafo por repositorio, e o rebuild ja tem lock proprio
#:   em `graph_hook_rebuild`, por diretorio de grafo.
#: - `relink_folder`: uma pasta por chamada.
#:
#: Para essas, a protecao do dado compartilhado e a trava do estado do indice
#: em `notes.atualizar_estado`, e nao a exclusao mutua da tarefa.


def _familia(task_name: str) -> str:
    """`vault_reindex: incremental` e `vault_reindex:full` sao a mesma tarefa.

    O nome carrega o modo depois do dois-pontos, e os dois modos escrevem o
    mesmo arquivo. Comparar o nome inteiro deixaria um incremental e um full
    correrem juntos, que e justamente o par pior.
    """
    return task_name.split(":", 1)[0].strip()


def em_andamento(task_name: str, chave_args: str | None = None) -> str | None:
    """job_id de um job da mesma familia ainda rodando (ou na fila), ou None.

    Com `chave_args`, so conta o job com os MESMOS argumentos. Sem isso, um
    `ingest_folder` da pasta B devolvia o job da pasta A e B nunca rodava:
    medido em 05/10/2026, dois pedidos seguidos (rtk e headroom) voltaram com
    o mesmo job_id, a resposta do segundo dizendo `source: headroom`, e so o
    rtk foi indexado.
    """
    with _lock:
        return _em_andamento_sem_trava(task_name, chave_args)


def _em_andamento_sem_trava(task_name: str, chave_args: str | None = None) -> str | None:
    familia = _familia(task_name)
    for jid, j in _jobs.items():
        if j["status"] in ("running", "queued") and _familia(j["task"]) == familia:
            if chave_args is None or j.get("args_key") == chave_args:
                return jid
    return None


#: Uma trava por familia exclusiva: pedidos com argumentos diferentes esperam
#: a vez em vez de rodar juntos (o defeito de 31/08) ou de sumir (o de 05/10).
_TRAVAS_FAMILIA: dict[str, threading.Lock] = {}


def _chave_args(args, kwargs) -> str:
    import json as _json
    try:
        return _json.dumps([list(args), kwargs], sort_keys=True, default=str)
    except (TypeError, ValueError):
        return repr((args, kwargs))


def _erro_devolvido(result) -> str | None:
    """O erro de um trabalho que DEVOLVEU o contrato de erro do projeto em vez de levantar.

    `{"error": <valor verdadeiro>}` no topo do resultado, como a ingestao de um caminho que nao
    existe. O job ficava `done` com `error: None` (medido em 25/12/2026): quem olha so o
    `status` do `task_status` lia sucesso. Chave vazia, lista `errors` de erro parcial e erro
    aninhado nao contam: o trabalho rodou.
    """
    if isinstance(result, dict) and result.get("error"):
        return str(result["error"])
    return None


def _desfecho(result) -> dict:
    """`status`, `result` e, na recusa devolvida, `error`. O resultado fica inteiro nos dois casos."""
    erro = _erro_devolvido(result)
    if erro is None:
        return {"status": "done", "result": result}
    return {"status": "error", "result": result, "error": erro}


#: job_id -> {tarefa: quem espera o desfecho de um job que outro pedido abriu}.
_ouvintes: dict[str, dict] = {}


def _terminar(job_id: str, update: dict, fn, trava) -> None:
    """Grava o estado final, solta a trava da familia e avisa quem se juntou ao job: o erro (ou None) e a tarefa
    da agenda que o proprio job ja contou."""
    with _lock:
        _jobs[job_id].update(update)
        ouvintes = _ouvintes.pop(job_id, {})
    if trava is not None:  # antes dos avisos: `rodar_exclusivo` espera por ela segurando o `_lock`
        trava.release()
    for ouvinte in ouvintes.values():
        try:
            ouvinte(update.get("error"), getattr(fn, "tarefa", None))
        except Exception as e:  # noqa: BLE001 - o trabalho terminou; um ouvinte nao muda isso
            logger.warning("Job %s: aviso do desfecho falhou: %s", job_id, e)


def submit(task_name: str, fn, *args, **kwargs) -> str:
    """Run fn(*args, **kwargs) in a daemon thread. Returns a job_id immediately.

    Para uma tarefa de `TAREFAS_EXCLUSIVAS` que ja esteja rodando, devolve o
    job_id DAQUELA em vez de abrir uma segunda. Quem pediu continua com um id
    para consultar, e recebe o resultado do trabalho que ja estava em curso, que
    e o que um hook disparado duas vezes precisa. O job consultado diz quantos
    pedidos foram absorvidos, para que isso nao seja invisivel.
    """
    exclusiva = _familia(task_name) in TAREFAS_EXCLUSIVAS
    chave = _chave_args(args, kwargs)
    job_id = uuid.uuid4().hex[:8]
    # Procurar e registrar na mesma trava: entre uma e outra, dois pedidos iguais e simultaneos nao se
    # viam e a tarefa rodava duas vezes seguidas (2 em 4.000 rodadas, medido em 29/12/2026).
    with _lock:
        if exclusiva:
            # Mesmo pedido, mesmos argumentos: o hook disparado duas vezes. Junta.
            existente = _em_andamento_sem_trava(task_name, chave)
            if existente:
                j = _jobs[existente]
                j["pedidos_coalescidos"] = j.get("pedidos_coalescidos", 0) + 1
                # `fn` nao vai rodar: quem precisa do desfecho o recebe do job que esta em curso.
                # Um por tarefa: pedida duas vezes durante o mesmo job, ela tem um desfecho so.
                if callable(getattr(fn, "ao_juntar", None)):
                    _ouvintes.setdefault(existente, {})[getattr(fn, "tarefa", None)] = fn.ao_juntar
                logger.info("Job %s (%s) ja esta rodando; pedido de %s absorvido",
                            existente, j["task"], task_name)
                return existente
        na_fila = exclusiva and _em_andamento_sem_trava(task_name) is not None
        _jobs[job_id] = {
            "job_id": job_id,
            "task": task_name,
            "args_key": chave,
            # Exclusiva com outra da familia em curso: fica na fila ate a vez.
            "status": "queued" if na_fila else "running",
            "started": datetime.now().isoformat(),
            "finished": None,
            "result": None,
            "error": None,
        }

    def _worker():
        trava = None
        if exclusiva:
            with _lock:
                trava = _TRAVAS_FAMILIA.setdefault(_familia(task_name), threading.Lock())
            trava.acquire()
            with _lock:
                _jobs[job_id]["status"] = "running"
                _jobs[job_id]["started"] = datetime.now().isoformat()
        started_at = datetime.now()
        try:
            result = fn(*args, **kwargs)
            update = {**_desfecho(result), "finished": datetime.now().isoformat()}
            if update["status"] == "error":
                logger.error("Background job %s (%s) returned an error: %s", job_id, task_name, update["error"])
        except BaseException as e:  # noqa: BLE001
            # BaseException, e nao so Exception: o trabalho que sai por SystemExit
            # (graph/callflow_html.py e graph/extract.py levantam, com a mensagem
            # dentro) matava a thread calado. O job ficava em "running" para
            # sempre e a trava da familia, pega ali em cima, nunca era solta: o
            # proximo da familia esperava em "queued" sem fim.
            erro = str(e)
            if not isinstance(e, Exception):
                erro = f"{type(e).__name__}: {erro}" if erro else type(e).__name__
            logger.error("Background job %s (%s) failed: %s", job_id, task_name, erro)
            update = {"status": "error", "error": erro, "finished": datetime.now().isoformat()}
        # Recorded before the status flip so that a caller observing "done"
        # always sees the run already reflected in typical_seconds(). Only
        # successful runs shape the estimate: a job that raised after 2s, or
        # that returned its refusal in tenths of a second, says nothing about
        # how long the work actually takes.
        if update["status"] == "done":
            _record_duration(task_name, (datetime.now() - started_at).total_seconds())
        _terminar(job_id, update, fn, trava)

    threading.Thread(target=_worker, daemon=True, name=f"job-{job_id}").start()
    logger.info("Submitted background job %s: %s", job_id, task_name)
    return job_id


class FamiliaOcupada(RuntimeError):
    """Ja ha um job da mesma familia exclusiva rodando ou na fila.

    `job_id`, `task` e `status` sao os do job que esta no caminho, para quem
    recusa poder dizer qual consultar.
    """

    def __init__(self, job_id: str, task: str, status: str):
        super().__init__(f"{_familia(task)} is already {status} as job {job_id}")
        self.job_id = job_id
        self.task = task
        self.status = status


def rodar_exclusivo(task_name: str, fn, *args, **kwargs):
    """Roda fn(*args, **kwargs) NESTA thread, como job da familia. Devolve o resultado.

    E o `submit` de quem precisa da resposta na mesma chamada: as ferramentas
    sincronas `run_maintenance`, `ingest_folder` e `ingest_configured`. Elas
    chamavam o trabalho direto, por fora do registro, e rodavam junto com o
    `_bg` da mesma familia (o gancho de inicio de sessao dispara um
    `run_maintenance_bg` quando o `_inbox` muda): 3 arquivos viraram 6 notas e
    3 erros na prova de 19/12/2026.

    Com um job da familia rodando ou na fila, levanta `FamiliaOcupada` sem
    chamar `fn`: a chamada sincrona tem o prazo do cliente em cima e nao pode
    esperar a vez como o `submit` espera. Sem nenhum, registra a chamada como
    job `running` e segura a trava da familia, entao um `submit` que chegue no
    meio entra em `queued` (ou se junta, se os argumentos forem os mesmos) em
    vez de comecar junto.

    Chame de dentro da thread que faz o trabalho, e nao em volta de um `await`:
    um `await` cancelado solta quem espera e deixa a thread trabalhando, e a
    familia ficaria livre com o trabalho ainda em curso.

    Tarefa fora de `TAREFAS_EXCLUSIVAS` roda direto, sem registro.
    """
    familia = _familia(task_name)
    if familia not in TAREFAS_EXCLUSIVAS:
        return fn(*args, **kwargs)
    job_id = uuid.uuid4().hex[:8]
    with _lock:
        for jid, j in _jobs.items():
            if j["status"] in ("running", "queued") and _familia(j["task"]) == familia:
                raise FamiliaOcupada(jid, j["task"], j["status"])
        trava = _TRAVAS_FAMILIA.setdefault(familia, threading.Lock())
        # Dentro do `_lock`: sem job da familia em curso, quem ainda segura a
        # trava e so um `_worker` que ja gravou o estado final e vai solta-la na
        # linha seguinte, sem precisar do `_lock`. A espera e de um instante, e
        # nenhum `submit` consegue registrar um job entre a conferencia e a trava.
        trava.acquire()
        _jobs[job_id] = {
            "job_id": job_id,
            "task": task_name,
            "args_key": _chave_args(args, kwargs),
            "status": "running",
            "started": datetime.now().isoformat(),
            "finished": None,
            "result": None,
            "error": None,
        }
    try:
        result = fn(*args, **kwargs)
        update = _desfecho(result)
        return result
    except BaseException as e:  # noqa: BLE001 - fecha o estado e deixa subir
        erro = str(e)
        if not isinstance(e, Exception):
            erro = f"{type(e).__name__}: {erro}" if erro else type(e).__name__
        update = {"status": "error", "error": erro}
        raise
    finally:
        update["finished"] = datetime.now().isoformat()
        _terminar(job_id, update, fn, trava)


def get(job_id: str) -> dict | None:
    """Return a snapshot of a job dict, or None if not found."""
    with _lock:
        job = _jobs.get(job_id)
        return dict(job) if job else None


def running_count() -> int:
    """Return the number of currently running background jobs."""
    with _lock:
        return sum(1 for j in _jobs.values() if j["status"] == "running")
