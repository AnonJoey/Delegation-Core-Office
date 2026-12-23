"""`SystemExit` de uma tarefa encerrava a thread da fila local.

`LocalTaskWorker._run_one` fecha a tarefa como erro e deixa subir a excecao que
nao e `Exception` (test_localworker_base_exception.py). No laco da thread
(`_run`) nada pegava essa excecao: ela passava pelo `finally` e encerrava a
`local-task-worker`. A tarefa seguinte ficava `queued` ate alguem chamar
`start()` de novo, sem aviso para quem a submeteu.

Agora o laco registra e segue para a proxima tarefa. `KeyboardInterrupt`
continua subindo, e `stop()` continua encerrando a thread.

Os testes nao dependem de relogio: o motor falso marca um evento na segunda
chamada, e a espera acaba quando o evento chega ou quando a thread morre.
"""
from __future__ import annotations

import asyncio
import threading

import pytest

from delegation_core import localqueue
from delegation_core.localworker import LocalTaskWorker


@pytest.fixture(autouse=True)
def armazem(tmp_path, monkeypatch):
    monkeypatch.setattr(localqueue, "STORE_PATH", tmp_path / "local_tasks.json")


class _Motor:
    """A primeira chamada levanta `exc`; as seguintes respondem e marcam `segunda`."""

    def __init__(self, exc):
        self.exc = exc
        self.chamadas = 0
        self.segunda = threading.Event()

    async def invoke(self, prompt, system="", task="default", force_local=False, **kw):
        self.chamadas += 1
        if self.chamadas == 1:
            raise self.exc
        self.segunda.set()
        return f"resposta para {prompt}"

    async def aclose(self):
        pass


def _duas_na_fila() -> tuple[str, str]:
    return localqueue.submit("primeira")["id"], localqueue.submit("segunda")["id"]


def _esperar(worker, evento) -> None:
    """Sai quando o evento chega ou quando a thread do worker morre, o que vier primeiro."""
    while worker.running and not evento.wait(0.01):
        pass


@pytest.mark.parametrize("exc", [SystemExit(3), asyncio.CancelledError("cancelada")],
                         ids=["SystemExit", "CancelledError"])
def test_a_thread_segue_para_a_proxima_tarefa(exc):
    um, dois = _duas_na_fila()
    motor = _Motor(exc)
    worker = LocalTaskWorker(motor, poll_seconds=0.01, idle_shutdown_sec=0)

    worker.start()
    _esperar(worker, motor.segunda)
    viva = worker.running
    worker.stop(timeout=30)

    assert motor.segunda.is_set() and viva, "a thread local-task-worker morreu na primeira tarefa: a fila parou"
    primeira, segunda = localqueue.get(um), localqueue.get(dois)
    assert primeira["status"] == "error" and type(exc).__name__ in primeira["error"]
    assert segunda["status"] == "done" and segunda["result"] == "resposta para segunda"
    assert not worker.running, "stop() nao encerrou a thread"


def test_keyboard_interrupt_continua_subindo(monkeypatch):
    chegou = []
    monkeypatch.setattr(threading, "excepthook", lambda args: chegou.append(args.exc_type))
    um, dois = _duas_na_fila()
    motor = _Motor(KeyboardInterrupt())
    worker = LocalTaskWorker(motor, poll_seconds=0.01, idle_shutdown_sec=0)

    worker.start()
    worker._thread.join(30)

    assert not worker.running and not motor.segunda.is_set()
    assert chegou == [KeyboardInterrupt]
    assert localqueue.get(um)["status"] == "error", "a tarefa interrompida fecha antes de a excecao subir"
    assert localqueue.get(dois)["status"] == "queued"
