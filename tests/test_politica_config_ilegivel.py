"""`tool_policies` com o config.json ilegivel: a politica nao pode falhar liberando.

Medido em 29/12/2026: com o daemon no ar, uma virgula a mais no config.json fazia a ferramenta
bloqueada voltar a passar, sem linha no log.
"""

from __future__ import annotations

import json
import logging
import os

import pytest

from delegation_core.governanca import Aprovacoes, middleware
from delegation_core.governanca.middleware import PoliticaMiddleware

BOM = {"tool_policies": {"*": {"dag_run": "block"}}}


@pytest.fixture
def politica(tmp_path, monkeypatch):
    monkeypatch.setattr(middleware, "_CACHE", {})
    arq = tmp_path / "config.json"
    m = PoliticaMiddleware(arq, Aprovacoes(tmp_path / "a.json"), cliente=lambda: "x")
    relogio = iter(range(1, 100))

    def grava(conteudo: bytes):
        arq.write_bytes(conteudo)
        t = next(relogio) * 1_000_000_000
        os.utime(arq, ns=(t, t))  # mtime distinto a cada gravacao, sem depender do relogio do disco

    return m, grava, arq


@pytest.mark.parametrize("estrago", [b'{"tool_policies": {},}', b"\xff\xfe{", b"[]"], ids=["json", "binario", "lista"])
def test_a_ultima_politica_boa_continua_valendo(politica, caplog, estrago):
    m, grava, _ = politica
    grava(json.dumps(BOM).encode())
    assert "policy_blocked" in m.decidir("x", "dag_run", {})
    grava(estrago)
    with caplog.at_level(logging.WARNING):
        assert "policy_blocked" in m.decidir("x", "dag_run", {})
        assert m.decidir("x", "write_note", {}) is None  # o que nao estava bloqueado segue passando
    assert sum("could not be read" in r.getMessage() for r in caplog.records) == 1  # um aviso por gravacao
    grava(json.dumps({"tool_policies": {}}).encode())
    assert m.decidir("x", "dag_run", {}) is None


def test_sem_politica_lida_antes_so_passa_leitura(politica):
    m, grava, _ = politica
    grava(b"{quebrado")
    assert m.decidir("x", "search_vault", {}) is None
    for ferramenta in ("write_note", "dag_run"):
        assert "policy_blocked" in m.decidir("x", ferramenta, {})


def test_sem_config_nada_muda(politica):
    m, _, arq = politica
    assert not arq.exists() and m.decidir("x", "dag_run", {}) is None


def test_a_politica_de_um_arquivo_nao_vale_para_outro(politica, tmp_path):
    m, grava, _ = politica
    grava(json.dumps(BOM).encode())
    assert middleware.ler_politicas(m.caminho_config) == BOM["tool_policies"]
    outro = tmp_path / "outro.json"
    outro.write_bytes(b"{quebrado")
    assert middleware.ler_politicas(outro) == middleware.SO_LEITURA
