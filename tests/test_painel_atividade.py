"""O mapa de atividade do vault (painel_atividade; GET /api/vault/activity).

O historico grava cada versao com a hora. O mapa conta, por dia, as versoes escritas por agentes e por outras maos, e
deixa de fora a primeira varredura (que fotografa todas as notas sem que nenhuma tenha mudado) e as fotografias "antes
de ...". O relogio entra por argumento (`agora`) e as horas sao meio-dia local, para o teste nao depender do fuso.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from delegation_core import historico_vault, painel_atividade
from delegation_core.historico import Historico


def _meio_dia(d: str) -> float:
    return datetime.fromisoformat(d + "T12:00:00").timestamp()


@pytest.fixture
def hist(monkeypatch, tmp_path):
    h = Historico(tmp_path / "hist")
    relogio = {"t": 0.0}
    monkeypatch.setattr(historico_vault, "abrir", lambda cfg: h)
    from delegation_core.historico import armazem
    monkeypatch.setattr(armazem, "time", SimpleNamespace(time=lambda: relogio["t"]))

    def gravar(dia: str, caminho: str, texto: str, origem: str):
        relogio["t"] = _meio_dia(dia)
        h.registrar(caminho, texto, origem=origem)

    yield h, gravar
    h.fechar()


def test_conta_por_dia_e_por_grupo(hist):
    h, gravar = hist
    gravar("2026-12-01", "a.md", "a1", "varredura")
    gravar("2026-12-01", "b.md", "b1", "varredura")
    gravar("2026-12-10", "a.md", "a2", "agente:s1")
    gravar("2026-12-10", "c.md", "c1", "agente:s1")
    gravar("2026-12-10", "b.md", "b2", "varredura")
    gravar("2026-12-10", "b.md", "b3", "antes de editar no painel")
    gravar("2026-12-11", "b.md", "b4", "editada no painel")
    r = painel_atividade.atividade(None, semanas=4, agora=_meio_dia("2026-12-14"))
    por_dia = {d["dia"]: d for d in r["dias"]}
    assert por_dia["2026-12-01"] == {"dia": "2026-12-01", "agentes": 0, "outras": 0}
    assert por_dia["2026-12-10"] == {"dia": "2026-12-10", "agentes": 2, "outras": 1}
    assert por_dia["2026-12-11"] == {"dia": "2026-12-11", "agentes": 0, "outras": 1}
    assert r["total"] == {"agentes": 2, "outras": 2}
    assert r["fora_da_conta"] == {"antes": 1, "primeira_varredura": 2}
    assert r["historico_desde"] == "2026-12-01"


def test_a_grade_e_de_semanas_inteiras_que_comecam_na_segunda(hist):
    r = painel_atividade.atividade(None, semanas=4, agora=_meio_dia("2026-12-14"))
    assert r["inicio"] == "2026-11-23" and datetime.fromisoformat(r["inicio"]).weekday() == 0
    assert r["dias"][-1]["dia"] == "2026-12-14" and len(r["dias"]) == 22
    dias = [datetime.fromisoformat(d["dia"]) for d in r["dias"]]
    assert all(b - a == timedelta(days=1) for a, b in zip(dias, dias[1:]))
    r = painel_atividade.atividade(None, semanas=4, agora=_meio_dia("2026-12-17"))
    assert r["inicio"] == "2026-11-23" and r["dias"][-1]["dia"] == "2026-12-17" and len(r["dias"]) == 25


def test_semanas_fora_do_limite(hist):
    assert painel_atividade.atividade(None, semanas=0, agora=_meio_dia("2026-12-14"))["semanas"] == 1
    assert painel_atividade.atividade(None, semanas=999, agora=_meio_dia("2026-12-14"))["semanas"] == 53


def test_historico_desligado(monkeypatch):
    monkeypatch.setattr(historico_vault, "abrir", lambda cfg: None)
    r = painel_atividade.atividade(None)
    assert r["error_type"] == "disabled"
