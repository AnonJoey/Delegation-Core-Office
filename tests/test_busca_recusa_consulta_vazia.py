"""search_vault recusa consulta em branco, em vez de devolver vizinho de um vetor vazio.

09/12/2026, daemon do gss: search_vault(query="   ") voltou com dois arquivos de dados de
teste de um repositorio clonado (colunas de numeros), confidence "high". vault_find_notes
com consulta em branco ja devolvia nada; ask_vault herda a recusa.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core.config import Config


@pytest.fixture
def vault(tmp_path, monkeypatch):
    cfg = Config(vault_path=str(tmp_path), search_threshold=0.0)
    monkeypatch.setattr(cfg, "route", lambda **k: "agent", raising=False)
    chamadas = []

    def search(q, **kw):
        chamadas.append(q)
        return [{"title": "ruido", "path": "Reference/ruido.md", "similarity": 0.66, "snippet": "1,2\n3,4"}]

    v = SimpleNamespace(cfg=cfg, search=search, chamadas=chamadas,
                        get_health_summary=lambda: {"total_notes": 1, "generated_notes": 0})
    monkeypatch.setattr(server, "_vault", v)
    monkeypatch.setattr(server, "_engine", SimpleNamespace(cfg=cfg))
    monkeypatch.setattr(server.busca_hibrida, "aplicavel", lambda *a, **k: False)
    return v


@pytest.mark.parametrize("consulta", ["", "   ", "\n\t "])
def test_consulta_em_branco_e_recusada_sem_buscar(vault, consulta):
    r = json.loads(asyncio.run(server.search_vault(query=consulta, scope="all")))
    assert r["error_type"] == "invalid_input" and "empty" in r["error"]
    assert vault.chamadas == []


def test_consulta_com_texto_continua(vault):
    r = json.loads(asyncio.run(server.search_vault(query="porta do llama", scope="all")))
    assert "error" not in r and vault.chamadas == ["porta do llama"]


def test_ask_vault_herda_a_recusa(vault):
    r = json.loads(asyncio.run(server.ask_vault(question="  ")))
    assert r["error_type"] == "invalid_input" and vault.chamadas == []
