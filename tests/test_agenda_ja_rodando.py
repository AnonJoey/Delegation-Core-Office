"""A tarefa que ja esta rodando nao roda de novo no mesmo processo (schedule_run junto com o laco).

So `devidas` olhava a marca `rodando`; `executar` marcava por cima e rodava a segunda vez. A ordem
aqui e por evento (a primeira execucao fica presa ate o teste soltar), sem depender de relogio.
"""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime
from types import SimpleNamespace

import delegation_core.server as server
from delegation_core import vigia
from delegation_core.agenda import Agenda, Tarefa

ESPERA = 30  # so para o teste nao pendurar se o defeito voltar; nenhum caminho certo espera isso


def _presa():
    """Um executor que entra, avisa e fica preso ate `soltar`; conta quantas vezes entrou.

    So a primeira entrada fica presa: com o defeito de volta, a segunda entra, e sai logo.
    """
    dentro, soltar, entradas = threading.Event(), threading.Event(), []

    def executor(args):
        entradas.append(threading.current_thread().name)
        if len(entradas) == 1:
            dentro.set()
            assert soltar.wait(ESPERA)
        return {"feito": True}

    return executor, dentro, soltar, entradas


def test_executar_recusa_a_tarefa_que_ja_esta_rodando(tmp_path):
    agenda = Agenda(tmp_path / "agenda.json", [Tarefa("sonho", "23 3 * * *", "sonho")])
    t = agenda.tarefas["sonho"]
    executor, dentro, soltar, entradas = _presa()
    primeira = threading.Thread(target=agenda.executar, args=(t, executor, datetime(2026, 12, 29, 3, 30)))
    primeira.start()
    try:
        assert dentro.wait(ESPERA)
        antes = agenda.estado("sonho")
        assert antes["rodando"] is True
        segunda = agenda.executar(t, lambda a: entradas.append("segunda"), datetime(2026, 12, 29, 3, 31))
        assert segunda == {"skipped": "running", "task": "sonho"}
        assert len(entradas) == 1
        # a recusa nao mexe em nada: nem ancora, nem contagem, nem a marca da que esta em curso
        assert agenda.estado("sonho") == antes
        assert json.loads((tmp_path / "agenda.json").read_text())["sonho"] == antes
    finally:
        soltar.set()
        primeira.join(ESPERA)
    e = agenda.estado("sonho")
    assert e["execucoes"] == 1 and e["ultimo_status"] == "ok" and "rodando" not in e
    # terminou: a proxima roda normalmente
    assert agenda.executar(t, lambda a: {})["execucoes"] == 2


def test_schedule_run_repassa_a_recusa(tmp_path, monkeypatch):
    raiz = tmp_path / "vault"
    raiz.mkdir()
    cfg = SimpleNamespace(vault=raiz, agenda_tarefas=[{"nome": "sonho-noturno", "cron": "23 3 * * *", "acao": "sonho"}])
    v = vigia.Vigia(cfg, vault=None, tracker=None, config_dir=tmp_path / "conf")
    executor, dentro, soltar, entradas = _presa()
    v.acoes = lambda: {"sonho": executor}
    monkeypatch.setattr(server, "_vigia", v)
    laco = threading.Thread(target=v.rodar, args=("sonho-noturno",))
    laco.start()
    try:
        assert dentro.wait(ESPERA)
        assert v.rodar("sonho-noturno") == {"skipped": "running", "task": "sonho-noturno"}
        resposta = json.loads(asyncio.run(server.schedule_run(name="sonho-noturno")))
        assert resposta == {"skipped": "running", "task": "sonho-noturno"}
        assert len(entradas) == 1
    finally:
        soltar.set()
        laco.join(ESPERA)
    assert v.agenda.estado("sonho-noturno")["execucoes"] == 1
