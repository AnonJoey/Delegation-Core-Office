"""`CancelledError` do motor deixava a tarefa local em `running`.

`LocalTaskWorker._run_one` fecha a tarefa com `finish` quando o motor responde
e quando ele levanta `Exception`. `asyncio.CancelledError` e `SystemExit` nao
sao `Exception`: saiam do `_run_one` sem fechar nada, a tarefa ficava `running`
e o proximo inicio do worker a devolvia para a fila, para a mesma falha (e o
que o proprio comentario do `except Exception` diz querer evitar).

Agora a tarefa chega a um estado final antes de a excecao seguir. O `_run_one`
nao engole: a mesma classe de excecao continua subindo ate o laco da thread
(`_run`), que registra e segue para a proxima tarefa
(test_localworker_thread_segue.py).

Sem thread e sem espera: `_run_one` e chamado direto, com um laco de eventos
do proprio teste.
"""
from __future__ import annotations

import asyncio

import pytest

from delegation_core import localqueue
from delegation_core.localworker import LocalTaskWorker


@pytest.fixture(autouse=True)
def armazem(tmp_path, monkeypatch):
    monkeypatch.setattr(localqueue, "STORE_PATH", tmp_path / "local_tasks.json")


class _Motor:
    def __init__(self, exc=None):
        self.exc = exc

    async def invoke(self, prompt, system="", task="default", force_local=False, **kw):
        if self.exc is not None:
            raise self.exc
        return f"resposta para {prompt}"

    async def aclose(self):
        pass


@pytest.fixture
def laco():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


def _pegar_uma() -> dict:
    t = localqueue.submit("resumir o vault")
    tarefa = localqueue.claim_next()
    assert tarefa["id"] == t["id"] and localqueue.get(t["id"])["status"] == "running"
    return tarefa


@pytest.mark.parametrize("exc", [asyncio.CancelledError("cancelada"), SystemExit(3)],
                         ids=["CancelledError", "SystemExit"])
def test_excecao_que_nao_e_exception_fecha_a_tarefa_e_continua_subindo(laco, exc):
    tarefa = _pegar_uma()
    worker = LocalTaskWorker(_Motor(exc), poll_seconds=0.01, idle_shutdown_sec=0)

    with pytest.raises(type(exc)):
        worker._run_one(laco, tarefa)

    registro = localqueue.get(tarefa["id"])
    assert registro["status"] == "error", "a tarefa ficou `running`: o proximo inicio a devolve para a fila"
    assert type(exc).__name__ in registro["error"]
    assert localqueue.requeue_orphans() == 0


def test_armazem_que_nao_grava_agora_guarda_o_fechamento_e_a_excecao_sobe(laco, monkeypatch):
    tarefa = _pegar_uma()
    worker = LocalTaskWorker(_Motor(asyncio.CancelledError()), poll_seconds=0.01, idle_shutdown_sec=0)

    def negado(task_id, **kw):
        raise PermissionError(13, "Acesso negado")

    with monkeypatch.context() as m:
        m.setattr(localqueue, "finish", negado)
        with pytest.raises(asyncio.CancelledError):
            worker._run_one(laco, tarefa)

    assert [(i, sorted(kw)) for i, kw in worker._pendentes] == [(tarefa["id"], ["error"])]
    # Com o armazem de volta, o fechamento guardado e gravado (e o que o `finally` do `_run` faz).
    assert worker._gravar_pendentes() is True
    assert localqueue.get(tarefa["id"])["status"] == "error"


def test_exception_comum_continua_fechando_sem_subir(laco):
    tarefa = _pegar_uma()
    worker = LocalTaskWorker(_Motor(RuntimeError("llama.cpp is not answering")), poll_seconds=0.01,
                             idle_shutdown_sec=0)

    worker._run_one(laco, tarefa)

    registro = localqueue.get(tarefa["id"])
    assert registro["status"] == "error" and registro["error"] == "RuntimeError: llama.cpp is not answering"


def test_resposta_normal_continua_fechando_como_feita(laco):
    tarefa = _pegar_uma()
    worker = LocalTaskWorker(_Motor(), poll_seconds=0.01, idle_shutdown_sec=0)

    worker._run_one(laco, tarefa)

    registro = localqueue.get(tarefa["id"])
    assert registro["status"] == "done" and registro["result"] == "resposta para resumir o vault"
