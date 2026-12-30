"""O trabalho que a agenda entrega a outra thread conta falha quando falha.

Ate 30/12/2026 o reindex noturno (fila de jobs) e a digestao continua (thread propria) voltavam na hora, a
agenda gravava ok e zerava `falhas_seguidas`: o erro ficava so no log, noite apos noite, sem alerta.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from delegation_core import digestao_vault, jobs, vigia
from tests._espera import PRAZO_S

AGORA = datetime(2026, 12, 30, 4, 10)


@pytest.fixture
def cfg(tmp_path):
    raiz = tmp_path / "vault"
    (raiz / "Fixes").mkdir(parents=True)
    return SimpleNamespace(vault=raiz, vault_folders=["Fixes"], agenda_tarefas=None, alertas_desktop=False)


def _montar(cfg, tmp_path, reindex, submeter=jobs.submit):
    return vigia.Vigia(cfg, SimpleNamespace(cfg=cfg, reindex_vault=reindex), config_dir=tmp_path / "conf",
                       submeter=submeter)


def _falha(force=False):
    raise RuntimeError("database disk image is malformed")


def _estado(v, nome, chave, valor):
    fim = time.monotonic() + PRAZO_S
    while v.agenda.estado(nome).get(chave) != valor and time.monotonic() < fim:
        time.sleep(0.01)
    assert v.agenda.estado(nome).get(chave) == valor
    return v.agenda.estado(nome)


def test_reindex_que_falha_duas_noites_vira_alerta(cfg, tmp_path):
    v = _montar(cfg, tmp_path, _falha)
    for noite in (1, 2):
        v.rodar("reindex-noturno", agora=AGORA + timedelta(days=noite))
        e = _estado(v, "reindex-noturno", "falhas_seguidas", noite)
    assert e["ultimo_status"] == "erro" and "malformed" in e["ultimo_erro"]
    assert [d.sujeito for d in vigia.regra_agenda_falhando(v.contexto())] == ["reindex-noturno"]


def test_reindex_que_volta_a_dar_certo_zera_as_falhas(cfg, tmp_path):
    v = _montar(cfg, tmp_path, lambda force=False: 3)
    v.agenda.concluir("reindex-noturno", "antes", "RuntimeError: x")
    v.rodar("reindex-noturno", agora=AGORA)
    e = _estado(v, "reindex-noturno", "falhas_seguidas", 0)
    assert e["ultimo_status"] == "ok" and "ultimo_erro" not in e


def test_enquanto_roda_nao_diz_ok_nem_zera_as_falhas(cfg, tmp_path):
    solta = threading.Event()
    v = _montar(cfg, tmp_path, lambda force=False: solta.wait(30))
    v.agenda.concluir("reindex-noturno", "antes", "RuntimeError: x")
    try:
        e = v.rodar("reindex-noturno", agora=AGORA)
        assert (e["ultimo_status"], e["falhas_seguidas"]) == ("em_segundo_plano", 1)
    finally:
        solta.set()
    _estado(v, "reindex-noturno", "ultimo_status", "ok")


@pytest.mark.parametrize("falha", [False, True])
def test_pedido_que_se_junta_a_um_reindex_em_curso_recebe_o_desfecho_dele(cfg, tmp_path, falha):
    # Em 30/12/2026 a tarefa ficava "em_segundo_plano" para sempre: a fila devolvia o job ja aberto e nao a chamava.
    solta, comecou = threading.Event(), threading.Event()

    def reindex(force=False):
        comecou.set()
        solta.wait(PRAZO_S)
        if falha:
            raise RuntimeError("disco cheio")

    v = _montar(cfg, tmp_path, reindex)
    try:
        aberto = jobs.submit("vault_reindex:incremental", reindex, force=False)
        assert comecou.wait(PRAZO_S)
        e = v.rodar("reindex-noturno", agora=AGORA)
        assert e["ultimo_resultado"] == {"job_id": aberto} and e["ultimo_status"] == "em_segundo_plano"
    finally:
        solta.set()
    e = _estado(v, "reindex-noturno", "ultimo_status", "erro" if falha else "ok")
    assert e["falhas_seguidas"] == int(falha)


def test_desfecho_que_chega_antes_do_fim_da_entrega_nao_e_coberto(cfg, tmp_path):
    def na_hora(nome, fn, **kw):
        try:
            fn(**kw)
        except RuntimeError:
            pass
        return "job1"
    v = _montar(cfg, tmp_path, _falha, submeter=na_hora)
    e = v.rodar("reindex-noturno", agora=AGORA)
    assert (e["ultimo_status"], e["falhas_seguidas"]) == ("erro", 1)
    assert e["ultimo_resultado"] == {"job_id": "job1"}


def test_digestao_em_segundo_plano_que_levanta_conta_falha(cfg, tmp_path, monkeypatch):
    def quebra(*a, **k):
        raise RuntimeError("llama-server nao subiu")
    monkeypatch.setattr(digestao_vault, "digerir", quebra)
    v = _montar(cfg, tmp_path, None)
    v.rodar("digestao-continua", agora=AGORA)
    e = _estado(v, "digestao-continua", "falhas_seguidas", 1)
    assert "nao subiu" in e["ultimo_erro"]


@pytest.mark.parametrize("nome", ["digestao-continua", "digestao-noturna"])
@pytest.mark.parametrize("r", [{"feitos": [], "vazias": [], "falhas": [{"transcricao": "a.md", "erro": "HTTP 500"}]},
                               {"feitos": [], "vazias": [], "falhas": [], "servidor_travado": "sem resposta"}])
def test_digestao_em_que_tudo_falha_conta_falha(cfg, tmp_path, monkeypatch, nome, r):
    monkeypatch.setattr(digestao_vault, "digerir", lambda *a, **k: r)
    v = _montar(cfg, tmp_path, None)
    v.rodar(nome, agora=AGORA)
    e = _estado(v, nome, "falhas_seguidas", 1)
    assert e["ultimo_status"] == "erro" and "sem nenhum resumo" in e["ultimo_erro"]
