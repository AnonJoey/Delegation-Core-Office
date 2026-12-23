"""Regra que quebra "resolvia" o alerta aberto dela, com o problema ainda la.

O motor de alertas junta os sujeitos que as regras devolvem nesta rodada e
resolve todo alerta que nao apareceu. Uma regra que levanta nao devolve nada:
os alertas abertos dela saiam como "resolvido" (o aviso de disco cheio fechado
com o disco ainda cheio), e quando a regra voltava a funcionar abria tudo de
novo, com a contagem de tempo zerada.

Agora a regra que quebrou vira o alerta `regra_quebrada` (como ja virava) e os
alertas dela ficam como estavam ate ela conseguir responder de novo.

A segunda metade do arquivo e a gravacao do estado. `avaliar` muda o estado na
memoria, grava, e so entao devolve os eventos da rodada. Com a troca do
alertas.json negada (PermissionError no Windows com o arquivo aberto por um
leitor) a excecao saia antes de os eventos chegarem a quem avisa, e o alerta ja
estava "disparando" na memoria: a rodada seguinte nao tinha transicao nenhuma
para avisar, e o "aberto" nao saia nunca mais. A troca era `os.replace` cru, uma
tentativa so; o pacote `alertas` nao importa o nucleo (test_agenda_alertas
guarda isso), entao o ajudante chega por parametro, como na `Agenda`.
"""
from __future__ import annotations

import json
import logging
import os
from types import SimpleNamespace

import pytest

from delegation_core import arquivos_json, vigia
from delegation_core.alertas import Disparo, MotorDeAlertas, Regra


class _Disco:
    """Regra de disco cheio que da para quebrar e consertar no meio do teste."""

    def __init__(self, cheios=("/",)):
        self.cheios = list(cheios)
        self.quebrada = False

    def __call__(self, ctx):
        if self.quebrada:
            raise OSError("statvfs falhou")
        return [Disparo(s, f"{s} cheio") for s in self.cheios]


def _motor(tmp_path, disco, para_s=0.0, outras=()):
    return MotorDeAlertas(tmp_path / "alertas.json", [Regra("disco_cheio", disco, "critico", para_s), *outras])


def _tipos(r) -> list[tuple[str, str, str]]:
    return [(e["tipo"], e["regra"], e["sujeito"]) for e in r["eventos"]]


def _abertos(r) -> set[tuple[str, str]]:
    return {(a["regra"], a["sujeito"]) for a in r["abertos"]}


def test_regra_que_quebra_nao_resolve_o_alerta_aberto_dela(tmp_path):
    disco = _Disco()
    m = _motor(tmp_path, disco)
    assert _tipos(m.avaliar(None, agora=100.0)) == [("aberto", "disco_cheio", "/")]

    disco.quebrada = True
    r = m.avaliar(None, agora=700.0)

    # So a quebra da regra e novidade: o disco cheio nao foi resolvido.
    assert _tipos(r) == [("aberto", "regra_quebrada", "regra:disco_cheio")]
    assert _abertos(r) == {("disco_cheio", "/"), ("regra_quebrada", "regra:disco_cheio")}
    assert ("disco_cheio", "/") in {(a["regra"], a["sujeito"]) for a in m.abertos()}


def test_quando_a_regra_volta_o_alerta_segue_o_mesmo_sem_abrir_de_novo(tmp_path):
    disco = _Disco()
    m = _motor(tmp_path, disco)
    m.avaliar(None, agora=100.0)
    disco.quebrada = True
    m.avaliar(None, agora=700.0)

    disco.quebrada = False
    r = m.avaliar(None, agora=1300.0)

    assert _tipos(r) == [("resolvido", "regra_quebrada", "regra:disco_cheio")]
    [aberto] = [a for a in r["abertos"] if a["regra"] == "disco_cheio"]
    assert aberto["desde"] == 100.0, "a contagem do alerta nao recomeca por causa da quebra"


def test_quando_a_regra_volta_e_o_problema_passou_ai_sim_resolve(tmp_path):
    disco = _Disco()
    m = _motor(tmp_path, disco)
    m.avaliar(None, agora=100.0)
    disco.quebrada = True
    m.avaliar(None, agora=700.0)

    disco.quebrada = False
    disco.cheios.clear()
    r = m.avaliar(None, agora=1300.0)

    resolvidos = {(e["regra"], e["sujeito"]): e for e in r["eventos"] if e["tipo"] == "resolvido"}
    assert set(resolvidos) == {("disco_cheio", "/"), ("regra_quebrada", "regra:disco_cheio")}
    assert resolvidos[("disco_cheio", "/")]["durou_s"] == 1200
    assert r["abertos"] == []


def test_alerta_pendente_da_regra_que_quebra_nao_some_calado(tmp_path):
    disco = _Disco()
    m = _motor(tmp_path, disco, para_s=600.0)
    assert [a["sujeito"] for a in m.avaliar(None, agora=100.0)["pendentes"]] == ["/"]

    disco.quebrada = True
    r = m.avaliar(None, agora=400.0)
    assert [(a["regra"], a["sujeito"]) for a in r["pendentes"]] == [("disco_cheio", "/")]

    disco.quebrada = False
    r = m.avaliar(None, agora=800.0)
    assert ("aberto", "disco_cheio", "/") in _tipos(r), "o periodo de espera conta desde a primeira vez"


def test_a_quebra_de_uma_regra_nao_segura_o_resolvido_das_outras(tmp_path):
    disco = _Disco()
    outra = _Disco(cheios=["fila"])
    m = _motor(tmp_path, disco, outras=[Regra("fila_parada", outra, "aviso", 0.0)])
    m.avaliar(None, agora=100.0)

    disco.quebrada = True
    outra.cheios.clear()
    r = m.avaliar(None, agora=700.0)

    assert ("resolvido", "fila_parada", "fila") in _tipos(r)
    assert ("disco_cheio", "/") in _abertos(r)


def test_a_quebra_fica_no_log_com_o_nome_da_regra(tmp_path, caplog):
    disco = _Disco()
    m = _motor(tmp_path, disco)
    m.avaliar(None, agora=100.0)

    disco.quebrada = True
    with caplog.at_level(logging.WARNING, logger="alertas"):
        m.avaliar(None, agora=700.0)

    assert any("disco_cheio" in r.getMessage() and "statvfs falhou" in r.getMessage() for r in caplog.records)


# ── gravacao do estado ───────────────────────────────────────────────────────

def _negada(origem, alvo):
    raise PermissionError(13, "Acesso negado", str(alvo))


def test_gravacao_negada_na_rodada_que_abre_nao_perde_o_aviso(tmp_path, monkeypatch):
    m = _motor(tmp_path, _Disco())
    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", _negada)
        with pytest.raises(PermissionError):
            m.avaliar(None, agora=100.0)

    na_memoria = (m.abertos(), m.eventos())

    r = m.avaliar(None, agora=700.0)
    assert _tipos(r) == [("aberto", "disco_cheio", "/")], "o aviso da abertura se perdeu"
    # A rodada negada nao valeu: nada ficou "disparando" na memoria sem o aviso ter saido.
    assert na_memoria == ([], [])
    assert json.loads((tmp_path / "alertas.json").read_text(encoding="utf-8"))["alertas"]["disco_cheio|/"]["estado"] \
        == "disparando"


def test_gravacao_negada_na_rodada_que_resolve_nao_perde_o_resolvido(tmp_path, monkeypatch):
    disco = _Disco()
    m = _motor(tmp_path, disco)
    m.avaliar(None, agora=100.0)
    disco.cheios.clear()
    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", _negada)
        with pytest.raises(PermissionError):
            m.avaliar(None, agora=400.0)

    na_memoria = [(a["regra"], a["sujeito"]) for a in m.abertos()]

    r = m.avaliar(None, agora=700.0)
    assert _tipos(r) == [("resolvido", "disco_cheio", "/")], "o aviso de resolvido se perdeu"
    assert r["eventos"][0]["durou_s"] == 600
    assert na_memoria == [("disco_cheio", "/")]


def test_o_motor_troca_pelo_ajudante_que_recebe(tmp_path):
    trocas = []

    def ajudante(origem, alvo):
        trocas.append(os.fspath(alvo))
        os.replace(origem, alvo)

    m = MotorDeAlertas(tmp_path / "alertas.json", [Regra("disco_cheio", _Disco(), "critico", 0.0)],
                       substituir=ajudante)
    m.avaliar(None, agora=100.0)

    assert trocas == [str(tmp_path / "alertas.json")]
    assert "disco_cheio|/" in json.loads((tmp_path / "alertas.json").read_text(encoding="utf-8"))["alertas"]


def test_o_vigia_monta_o_motor_com_o_ajudante_do_nucleo(tmp_path):
    cfg = SimpleNamespace(vault=tmp_path / "vault", vault_folders=[], historico_enabled=False,
                          alertas_desktop=False, agenda_tarefas=[])
    v = vigia.Vigia(cfg, SimpleNamespace(cfg=cfg), config_dir=tmp_path)
    assert v.alertas._substituir is arquivos_json.substituir
