"""`agenda_tarefas` com tipo errado: nada levanta, nada some calado, o erro diz o que foi recebido."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from delegation_core import vigia
from delegation_core.agenda import tarefas_de_config

ALERTAS = {"nome": "alertas", "cron": "*/10 * * * *", "acao": "alertas"}


def _vigia(tmp_path, lista):
    raiz = tmp_path / "vault"
    raiz.mkdir(exist_ok=True)
    cfg = SimpleNamespace(vault=raiz, agenda_tarefas=lista)
    return vigia.Vigia(cfg, vault=None, tracker=None, config_dir=tmp_path / "conf")


@pytest.mark.parametrize("valor,tipo", [(True, "bool"), (False, "bool"), (0, "int"), (5, "int"), ("", "str"),
                                        ("alertas", "str"), (dict(ALERTAS), "dict")])
def test_valor_que_nao_e_lista_nao_agenda_nada_e_diz_por_que(valor, tipo):
    """`true` levantava TypeError fora do try; `false`, `0` e `""` viravam lista vazia sem erro."""
    ok, erros = tarefas_de_config(valor)
    assert ok == [] and len(erros) == 1
    assert "agenda_tarefas must be a list" in erros[0] and "[]" in erros[0]
    assert f"got {tipo}" in erros[0] and "no routine was scheduled" in erros[0]


@pytest.mark.parametrize("valor", [True, False, 0, 5, "", "alertas", dict(ALERTAS)])
def test_vigia_monta_com_valor_que_nao_e_lista(tmp_path, valor):
    v = _vigia(tmp_path, valor)
    assert v.agenda.tarefas == {}
    assert len(v.erros_de_config) == 1 and "must be a list" in v.erros_de_config[0]


def test_ausente_e_lista_vazia_continuam_como_eram(tmp_path):
    padrao = _vigia(tmp_path, None)
    assert padrao.erros_de_config == [] and "alertas" in padrao.agenda.tarefas
    vazia = _vigia(tmp_path, [])
    assert vazia.erros_de_config == [] and vazia.agenda.tarefas == {}
    assert tarefas_de_config([]) == ([], [])


def test_item_que_nao_e_objeto_tem_mensagem_propria():
    ok, erros = tarefas_de_config(["alertas", dict(ALERTAS), 7])
    assert [t.nome for t in ok] == ["alertas"]
    assert len(erros) == 2
    assert "task 0" in erros[0] and "must be an object" in erros[0] and "got str" in erros[0]
    assert "task 2" in erros[1] and "got int" in erros[1]


@pytest.mark.parametrize("ligada", ["false", "true", 0, 1, None, []])
def test_ligada_so_aceita_booleano(ligada):
    """`"ligada": "false"` passava por bool() e a tarefa ficava ligada."""
    ok, erros = tarefas_de_config([{**ALERTAS, "ligada": ligada}])
    assert ok == []
    assert len(erros) == 1 and "ligada must be true or false" in erros[0] and "alertas" in erros[0]
    assert f"got {type(ligada).__name__}" in erros[0]


def test_ligada_booleana_vale():
    ok, erros = tarefas_de_config([{**ALERTAS, "ligada": False}, {**ALERTAS, "nome": "b", "ligada": True},
                                   {**ALERTAS, "nome": "c"}])
    assert erros == [] and [(t.nome, t.ligada) for t in ok] == [("alertas", False), ("b", True), ("c", True)]


# ── acao que nao existe ─────────────────────────────────────────────────────

def test_acao_que_nao_existe_sai_da_agenda_e_vira_erro(tmp_path):
    """Erro de digitacao, ou config que cita uma acao de versao mais nova depois de um rollback: a
    tarefa ficava na agenda, era chamada a cada ciclo para sempre e nada registrava."""
    from datetime import datetime, timedelta

    v = _vigia(tmp_path, [{"nome": "baixar", "cron": "*/30 * * * *", "acao": "baixar_nuven"}, dict(ALERTAS)])
    assert list(v.agenda.tarefas) == ["alertas"]
    assert len(v.erros_de_config) == 1
    erro = v.erros_de_config[0]
    assert "'baixar'" in erro and "unknown action 'baixar_nuven'" in erro and "not scheduled" in erro
    assert "baixar_nuvem" in erro  # as acoes que existem vem na mensagem

    chamadas = []
    rodar = v.rodar
    v.rodar = lambda nome, agora=None: chamadas.append(nome) or rodar(nome, agora=agora)
    v.acoes = lambda: {"alertas": lambda a: {"abertos": 0}}
    t = datetime(2026, 12, 29, 9, 0, 5)
    for _ in range(360):  # 3 horas de ciclos de 30 s
        v.ciclo(agora=t)
        t += timedelta(seconds=30)
    assert chamadas and set(chamadas) == {"alertas"}


def test_lista_padrao_so_tem_acao_que_existe(tmp_path):
    v = _vigia(tmp_path, None)
    assert v.erros_de_config == [] and len(v.agenda.tarefas) == len(vigia.TAREFAS_PADRAO)
