"""Um job que sai por SystemExit ficava em `running` para sempre e prendia a familia.

`jobs._worker` so pegava `Exception`. Um trabalho que levanta `SystemExit` (o
`graph/callflow_html.py` e o `graph/extract.py` levantam, com a mensagem de erro
dentro) mata a thread calado: o `threading` nao reporta `SystemExit`. O job nunca
recebia `finished` nem `error`, e a trava da familia exclusiva, pega no comeco do
`_worker`, nunca era solta. O proximo job da mesma familia (um reindex, por
exemplo) ficava em `queued` sem fim, e um pedido igual era "absorvido" pelo job
morto.

A espera dos testes e a propria thread do job terminar (`join`); o teto do `join`
so impede teste pendurado, nao mede tempo.
"""
from __future__ import annotations

import sys
import threading

import pytest

from delegation_core import jobs


@pytest.fixture
def isolado(monkeypatch, tmp_path):
    """Registro, travas e historico de duracao so deste teste."""
    monkeypatch.setattr(jobs, "_jobs", {})
    monkeypatch.setattr(jobs, "_TRAVAS_FAMILIA", {})
    monkeypatch.setattr(jobs, "_DURATIONS_PATH", tmp_path / "job_durations.json")


def _terminar(jid: str) -> None:
    for t in threading.enumerate():
        if t.name == f"job-{jid}":
            t.join(30)
            assert not t.is_alive(), "a thread do job nao terminou"


def _sai_com_mensagem():
    raise SystemExit("ERROR: invalid JSON in grafo.json")


def test_job_que_levanta_systemexit_termina_como_erro(isolado):
    jid = jobs.submit("graph_build", _sai_com_mensagem)
    _terminar(jid)

    j = jobs.get(jid)
    assert j["status"] == "error" and j["finished"]
    assert j["error"] == "SystemExit: ERROR: invalid JSON in grafo.json"
    assert jobs.running_count() == 0


@pytest.mark.parametrize("saida,erro", [(lambda: sys.exit(2), "SystemExit: 2"),
                                        (lambda: sys.exit(), "SystemExit")])
def test_o_erro_diz_que_foi_uma_saida_mesmo_sem_mensagem(isolado, saida, erro):
    jid = jobs.submit("graph_build", saida)
    _terminar(jid)

    assert jobs.get(jid)["status"] == "error"
    assert jobs.get(jid)["error"] == erro


def test_systemexit_solta_a_trava_da_familia_e_o_proximo_roda(isolado):
    a = jobs.submit("vault_reindex: full", _sai_com_mensagem)
    _terminar(a)

    # Conferido antes de submeter o proximo: com a trava presa ele esperaria para sempre.
    assert jobs.em_andamento("vault_reindex") is None
    assert not jobs._TRAVAS_FAMILIA["vault_reindex"].locked()

    b = jobs.submit("vault_reindex: incremental", lambda: "indexado")
    assert b != a
    _terminar(b)
    assert jobs.get(b)["status"] == "done" and jobs.get(b)["result"] == "indexado"


def test_excecao_comum_continua_com_o_texto_dela(isolado):
    def quebra():
        raise ValueError("pasta nao existe")

    jid = jobs.submit("relink_folder", quebra)
    _terminar(jid)

    assert jobs.get(jid)["status"] == "error"
    assert jobs.get(jid)["error"] == "pasta nao existe"
