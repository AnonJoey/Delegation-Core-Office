"""Busca vazia nomeia todo filtro que a estreitou, nao so o escopo.

09/12/2026, daemon do servidor gss: search_vault(client='clientequenaoexiste') voltou
vazia com "retry with scope='all' to widen". O indice dali nao tem cliente nenhum, entao
alargar o escopo nunca traria nada; o filtro que esvaziou a busca nao era citado.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core.config import Config


@pytest.fixture
def vazio(tmp_path, monkeypatch):
    cfg = Config(vault_path=str(tmp_path), search_threshold=0.0)
    monkeypatch.setattr(cfg, "route", lambda **k: "agent", raising=False)
    v = SimpleNamespace(cfg=cfg, search=lambda q, **kw: [],
                        get_health_summary=lambda: {"total_notes": 1, "generated_notes": 0})
    monkeypatch.setattr(server, "_vault", v)
    monkeypatch.setattr(server, "_engine", SimpleNamespace(cfg=cfg))
    monkeypatch.setattr(server.busca_hibrida, "aplicavel", lambda *a, **k: False)
    return v


def _sv(**kw):
    return json.loads(asyncio.run(server.search_vault(query="porta do llama", **kw)))


def test_cliente_entra_na_nota_com_o_caminho_para_a_lista(vazio):
    r = _sv(scope="all", client="clientequenaoexiste")
    assert r["sources"] == []
    assert "client='clientequenaoexiste'" in r["note"] and "vault_stats()" in r["note"]
    assert "scope=" not in r["note"]


def test_escopo_pasta_e_data_entram_juntos(vazio):
    r = _sv(scope="notes", folder="fixes", since="2026-12-01")
    assert "scope='notes'" in r["note"] and "folder='fixes'" in r["note"].lower() and "since='2026-12-01'" in r["note"]
    assert "vault_stats()" not in r["note"]


def test_sem_filtro_nao_ha_nota(vazio):
    assert "note" not in _sv(scope="all")


def test_a_nota_nao_tem_travessao(vazio):
    nota = _sv(scope="notes", client="x")["note"]
    assert chr(0x2014) not in nota and chr(0x2013) not in nota


def test_faixa_de_datas_invertida_e_recusada(vazio):
    # No daemon, since=2026-12-01 com until=2026-11-01 voltou vazia mandando alargar o escopo.
    r = _sv(scope="all", since="2026-12-01", until="2026-11-01")
    assert r["error_type"] == "invalid_input" and "2026-12-01" in r["error"] and "2026-11-01" in r["error"]


@pytest.mark.parametrize("desde, ate", [("2026-11-01", "2026-12-01"), ("2026-12-01", "2026-12-01"), ("2026-12-01", ""), ("", "2026-11-01")])
def test_faixa_valida_ou_aberta_continua(vazio, desde, ate):
    r = _sv(scope="all", since=desde, until=ate)
    assert "error" not in r and r["sources"] == []
