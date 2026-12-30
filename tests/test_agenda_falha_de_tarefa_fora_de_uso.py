"""A falha antiga de uma tarefa desligada ou tirada da lista para de acusar.

`falhas_seguidas` so zera quando a tarefa roda com sucesso. A que foi desligada (`ligada: false`)
ou saiu de `agenda_tarefas` nao roda mais, e a entrada dela continua no agenda.json: o alerta, o
doctor e o boletim seguiam acusando para sempre. A entrada no arquivo nao e apagada.
"""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from delegation_core import boletim, doctor_enriquecimento as de, vigia

ALERTAS = {"nome": "alertas", "cron": "*/10 * * * *", "acao": "alertas"}
DIGESTAO = {"nome": "digestao-continua", "cron": "27 0-7,19-23 * * *", "acao": "digestao"}
ERRO = "RuntimeError: o modelo local nao subiu"


@pytest.fixture
def base(tmp_path):
    raiz = tmp_path / "vault"
    raiz.mkdir()
    conf = tmp_path / "conf"

    def montar(lista):
        cfg = SimpleNamespace(vault=raiz, agenda_tarefas=lista, agenda_enabled=True,
                              historico_enabled=False, recordacao_enabled=False)
        v = vigia.Vigia(cfg, vault=None, tracker=None, config_dir=conf)

        def quebra(args):
            raise RuntimeError("o modelo local nao subiu")

        v.acoes = lambda: {"digestao": quebra, "alertas": lambda a: {}}
        return v, cfg

    # a tarefa falha duas vezes com a lista cheia; cada teste muda a lista depois
    v, _ = montar([ALERTAS, DIGESTAO])
    v.rodar("digestao-continua")
    v.rodar("digestao-continua")
    assert v.agenda.estado("digestao-continua")["falhas_seguidas"] == 2
    return SimpleNamespace(montar=montar, conf=conf)


def _no_disco(base):
    return json.loads((base.conf / "agenda.json").read_text())["digestao-continua"]


def test_ligada_e_na_lista_continua_acusando(base):
    """O controle: sem isto os outros testes passariam com uma regra que nunca dispara."""
    v, cfg = base.montar([ALERTAS, DIGESTAO])
    assert [d.sujeito for d in vigia.regra_agenda_falhando(v.contexto())] == ["digestao-continua"]
    r = de.check_agenda(cfg, base.conf)
    assert r["status"] == "error" and "digestao-continua failing" in r["detail"]
    assert boletim.coletar(cfg, base.conf, time.time() - 86400)["tarefas_falhando"] == {"digestao-continua": ERRO}


def test_tarefa_desligada_para_de_acusar(base):
    v, cfg = base.montar([ALERTAS, {**DIGESTAO, "ligada": False}])
    assert vigia.regra_agenda_falhando(v.contexto()) == []
    assert de.check_agenda(cfg, base.conf)["status"] == "ok"
    f = boletim.coletar(cfg, base.conf, time.time() - 86400)
    assert f["tarefas_falhando"] == {} and not boletim.tem_o_que_dizer(f)
    assert _no_disco(base)["falhas_seguidas"] == 2  # nada foi apagado


def test_tarefa_tirada_da_lista_para_de_acusar(base):
    v, cfg = base.montar([ALERTAS])
    assert vigia.regra_agenda_falhando(v.contexto()) == []
    assert de.check_agenda(cfg, base.conf)["status"] == "ok"
    f = boletim.coletar(cfg, base.conf, time.time() - 86400)
    assert f["tarefas_falhando"] == {} and not boletim.tem_o_que_dizer(f)
    assert _no_disco(base)["falhas_seguidas"] == 2 and _no_disco(base)["ultimo_erro"] == ERRO


def test_religada_volta_a_acusar(base):
    base.montar([ALERTAS, {**DIGESTAO, "ligada": False}])
    v, cfg = base.montar([ALERTAS, DIGESTAO])
    assert [d.sujeito for d in vigia.regra_agenda_falhando(v.contexto())] == ["digestao-continua"]
    assert de.check_agenda(cfg, base.conf)["status"] == "error"
