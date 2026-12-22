"""Troca do agenda.json negada no inicio da tarefa deixava "rodando" preso na memoria.

`Agenda.executar` marca `rodando` e move a ancora na memoria, e so entao grava. A
gravacao termina numa troca de arquivo; se ela e negada (PermissionError no
Windows com o agenda.json aberto por um leitor, disco cheio), a excecao sai do
`executar` antes de o executor rodar, e a marca ficava: `devidas` pula toda
tarefa com `rodando`, entao ela nao rodava mais ate o daemon reiniciar
(`destravar_orfas`). A troca era `os.replace` cru, uma tentativa so, quando o
resto do nucleo usa `arquivos_json.substituir`, que insiste enquanto o destino esta
aberto.

O pacote `agenda` nao importa o nucleo (test_agenda_alertas guarda isso), entao
o ajudante chega por parametro: quem monta a Agenda no daemon e o vigia.
"""
from __future__ import annotations

import json
import os
from datetime import datetime as D
from types import SimpleNamespace

import pytest

from delegation_core import arquivos_json, vigia
from delegation_core.agenda import Agenda, Tarefa


def _negada(origem, alvo):
    raise PermissionError(13, "Acesso negado", str(alvo))


@pytest.fixture
def devida(tmp_path):
    """Uma agenda com a tarefa `hist` ja ancorada e devida a 01:00."""
    ag = Agenda(tmp_path / "agenda.json", [Tarefa("hist", "0 * * * *", "historico")])
    ag.devidas(D(2026, 9, 27, 0, 30))
    [t] = ag.devidas(D(2026, 9, 27, 1, 0))
    return ag, t


def test_troca_negada_no_inicio_nao_deixa_a_tarefa_presa(devida, monkeypatch):
    ag, t = devida
    rodou = []
    with monkeypatch.context() as m:
        m.setattr(os, "replace", _negada)
        with pytest.raises(PermissionError):
            ag.executar(t, lambda a: rodou.append(1), agora=D(2026, 9, 27, 1, 0))

    assert rodou == [], "o executor nao roda sem a marca gravada"
    assert "rodando" not in ag.estado("hist")
    assert ag.estado("hist")["ancora"] == "2026-09-27T00:30:00", "a ancora volta para onde estava"
    # Com a troca de volta, a tarefa e devida de novo e roda.
    assert [x.nome for x in ag.devidas(D(2026, 9, 27, 1, 0))] == ["hist"]
    assert ag.executar(t, lambda a: "ok", agora=D(2026, 9, 27, 1, 0))["ultimo_status"] == "ok"
    assert "rodando" not in json.loads(ag.caminho.read_text(encoding="utf-8"))["hist"]


def test_a_agenda_troca_pelo_ajudante_que_recebe(tmp_path):
    trocas = []

    def ajudante(origem, alvo):
        trocas.append((os.fspath(origem), os.fspath(alvo)))
        os.replace(origem, alvo)

    ag = Agenda(tmp_path / "agenda.json", [Tarefa("hist", "0 * * * *", "historico")], substituir=ajudante)
    ag.devidas(D(2026, 9, 27, 0, 30))

    assert len(trocas) == 1 and trocas[0][1] == str(tmp_path / "agenda.json")
    assert json.loads((tmp_path / "agenda.json").read_text(encoding="utf-8"))["hist"]["ancora"] == "2026-09-27T00:30:00"


def test_o_vigia_monta_a_agenda_com_o_ajudante_do_nucleo(tmp_path):
    cfg = SimpleNamespace(vault=tmp_path / "vault", vault_folders=[], historico_enabled=False,
                          alertas_desktop=False, agenda_tarefas=[])
    v = vigia.Vigia(cfg, SimpleNamespace(cfg=cfg), config_dir=tmp_path)
    assert v.agenda._substituir is arquivos_json.substituir
