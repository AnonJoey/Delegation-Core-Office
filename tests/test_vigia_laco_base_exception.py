"""`SystemExit` saindo de um ciclo encerrava a thread `vigia`, calada.

O laco do daemon (`Vigia.iniciar`) chamava `self.ciclo()` dentro de um
`except Exception`. `Agenda.executar` fecha o estado da tarefa e deixa subir o
`SystemExit` (ou o `asyncio.CancelledError`) de uma acao; a excecao passava pelo
`ciclo`, pelo `except Exception` do laco e encerrava a thread. O
`threading.excepthook` padrao nao imprime `SystemExit`: a agenda inteira (o
historico, o reindex, os alertas) parava ate o daemon reiniciar, sem uma linha
no log.

Agora a excecao vai para o log com o tipo e a mensagem e o laco segue para o
ciclo seguinte. `KeyboardInterrupt` continua subindo, e o evento de parada
continua encerrando o laco.

Os testes nao dependem de relogio: o `ciclo` falso marca um evento, e a espera
acaba quando o evento chega ou quando a thread morre.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from types import SimpleNamespace

import pytest

from delegation_core import vigia


@pytest.fixture
def v(tmp_path):
    cfg = SimpleNamespace(vault=tmp_path / "vault", vault_folders=[], historico_enabled=False,
                          alertas_desktop=False, agenda_tarefas=[])
    v = vigia.Vigia(cfg, SimpleNamespace(cfg=cfg), config_dir=tmp_path)
    yield v
    v.parar()
    if v._thread is not None:
        v._thread.join(30)


def _ciclo_que_levanta_uma_vez(exc):
    """Devolve (ciclo, evento): o primeiro ciclo levanta `exc`, o segundo marca o evento."""
    chamadas = []
    segundo = threading.Event()

    def ciclo():
        chamadas.append(1)
        if len(chamadas) == 1:
            raise exc
        segundo.set()

    return ciclo, segundo


def _esperar(v, evento) -> None:
    """Sai quando o evento chega ou quando a thread do vigia morre, o que vier primeiro."""
    while v._thread.is_alive() and not evento.wait(0.01):
        pass


@pytest.mark.parametrize("exc", [SystemExit(3), asyncio.CancelledError("cancelada")],
                         ids=["SystemExit", "CancelledError"])
def test_excecao_que_nao_e_exception_nao_encerra_a_thread_do_vigia(v, exc):
    v.ciclo, segundo = _ciclo_que_levanta_uma_vez(exc)

    v.iniciar(intervalo=0.001)
    _esperar(v, segundo)

    assert segundo.is_set(), "a thread do vigia morreu no primeiro ciclo: a agenda parou"
    assert v._thread.is_alive()


def test_system_exit_do_ciclo_vai_para_o_log_com_o_tipo_e_a_mensagem(v, caplog):
    v.ciclo, segundo = _ciclo_que_levanta_uma_vez(SystemExit("acao pediu para sair"))

    with caplog.at_level(logging.WARNING, logger="vigia"):
        v.iniciar(intervalo=0.001)
        _esperar(v, segundo)

    linhas = [r.getMessage() for r in caplog.records if r.name == "vigia"]
    assert any("SystemExit" in m and "acao pediu para sair" in m for m in linhas), linhas


def test_parar_continua_encerrando_o_laco_depois_de_um_system_exit(v):
    v.ciclo, segundo = _ciclo_que_levanta_uma_vez(SystemExit(3))
    v.iniciar(intervalo=0.001)
    _esperar(v, segundo)
    assert v._thread.is_alive()

    v.parar()
    v._thread.join(30)

    assert not v._thread.is_alive(), "o evento de parada nao encerrou o laco"


def test_keyboard_interrupt_continua_subindo(v, monkeypatch):
    """O laco nao engole `KeyboardInterrupt`: a thread termina e a excecao chega ao excepthook."""
    chegou = []
    monkeypatch.setattr(threading, "excepthook", lambda args: chegou.append(args.exc_type))
    v.ciclo, segundo = _ciclo_que_levanta_uma_vez(KeyboardInterrupt())

    v.iniciar(intervalo=0.001)
    v._thread.join(30)

    assert not v._thread.is_alive() and not segundo.is_set()
    assert chegou == [KeyboardInterrupt]
