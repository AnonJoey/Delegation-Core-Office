"""`SystemExit` do executor deixava a tarefa agendada presa em "rodando".

`Agenda.executar` marca `rodando`, grava, chama o executor e fecha o estado. O
`except Exception` em volta do executor nao pega `SystemExit`, `KeyboardInterrupt`
nem `asyncio.CancelledError`: a excecao saia do `executar` sem passar pelo
fechamento, `rodando` ficava gravado no agenda.json e na memoria, e `devidas`
pula toda tarefa com `rodando`. Ela nao rodava mais ate o daemon reiniciar
(`destravar_orfas`).

Agora o estado fecha antes de a excecao seguir. A agenda nao engole: quem
levantou `SystemExit` ou `CancelledError` continua vendo a mesma excecao subir.
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime as D

import pytest

from delegation_core.agenda import Agenda, Tarefa

UMA = D(2026, 9, 27, 1, 0)
DUAS = D(2026, 9, 27, 2, 0)


@pytest.fixture
def devida(tmp_path):
    """Uma agenda com a tarefa `hist` ja ancorada e devida a 01:00."""
    ag = Agenda(tmp_path / "agenda.json", [Tarefa("hist", "0 * * * *", "historico")])
    ag.devidas(D(2026, 9, 27, 0, 30))
    [t] = ag.devidas(UMA)
    return ag, t


def _levanta(exc):
    def executor(args):
        raise exc
    return executor


def _no_disco(ag) -> dict:
    return json.loads(ag.caminho.read_text(encoding="utf-8"))["hist"]


@pytest.mark.parametrize("exc", [SystemExit(3), KeyboardInterrupt(), asyncio.CancelledError("cancelada")],
                         ids=["SystemExit", "KeyboardInterrupt", "CancelledError"])
def test_excecao_que_nao_e_exception_nao_deixa_a_tarefa_presa(devida, exc):
    ag, t = devida

    with pytest.raises(type(exc)) as subiu:
        ag.executar(t, _levanta(exc), agora=UMA)

    assert subiu.value is exc, "a mesma excecao continua subindo"
    assert "rodando" not in ag.estado("hist"), "a marca ficou na memoria: `devidas` pula a tarefa"
    assert "rodando" not in _no_disco(ag), "a marca ficou gravada no agenda.json"
    # No horario seguinte ela e devida de novo e roda.
    assert [x.nome for x in ag.devidas(DUAS)] == ["hist"]
    assert ag.executar(t, lambda a: "ok", agora=DUAS)["ultimo_status"] == "ok"


def test_a_execucao_interrompida_fica_registrada_como_falha(devida):
    ag, t = devida

    with pytest.raises(SystemExit):
        ag.executar(t, _levanta(SystemExit(3)), agora=UMA)

    e = _no_disco(ag)
    assert e.get("ultimo_status") == "erro"
    assert e.get("ultimo_erro") == "SystemExit: 3"
    assert e.get("falhas_seguidas") == 1 and e.get("execucoes") == 1
    assert e.get("ultima_execucao") == "2026-09-27T01:00:00"


def test_gravacao_que_falha_ao_fechar_nao_troca_a_excecao_que_esta_subindo(devida, monkeypatch):
    ag, t = devida
    de_verdade = os.replace

    def executor(args):
        # A marca "rodando" ja foi gravada; daqui em diante a troca do agenda.json e negada.
        monkeypatch.setattr(os, "replace", _negada)
        raise SystemExit(3)

    def _negada(origem, alvo):
        raise PermissionError(13, "Acesso negado", str(alvo))

    with pytest.raises(SystemExit) as subiu:
        ag.executar(t, executor, agora=UMA)

    assert any("agenda" in n for n in getattr(subiu.value, "__notes__", [])), "a falha da gravacao some sem aviso"
    assert "rodando" not in ag.estado("hist"), "na memoria o estado fecha mesmo sem conseguir gravar"
    monkeypatch.setattr(os, "replace", de_verdade)
    assert ag.executar(t, lambda a: "ok", agora=DUAS)["ultimo_status"] == "ok"
    assert "rodando" not in _no_disco(ag)


def test_exception_comum_continua_registrada_e_nao_propagada(devida):
    ag, t = devida

    r = ag.executar(t, _levanta(RuntimeError("quebrou")), agora=UMA)

    assert r["ultimo_status"] == "erro" and r["ultimo_erro"] == "RuntimeError: quebrou"
    assert "rodando" not in _no_disco(ag)
