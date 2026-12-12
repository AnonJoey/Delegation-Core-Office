"""Acento como caractere, nao como escape, nas respostas de busca.

Medido em 12/12/2026 no daemon do servidor gss: search_vault, vault_find_similar e vault_find_notes
respondiam com `\\u00e9` no lugar de `e` com acento. Nos 800 primeiros caracteres das 81.559 notas do
vault de la, os escapes somam 5,3% a mais. ask_vault e process_get ja respondiam sem escape.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core.config import Config


@pytest.fixture
def servidor(tmp_path, monkeypatch):
    cfg = Config(vault_path=str(tmp_path), search_threshold=0.0)
    monkeypatch.setattr(cfg, "route", lambda **k: "agent", raising=False)
    acerto = {"title": "Rota de câmbio", "path": "Notes/rota.md", "folder": "Notes", "kind": "note",
              "subkind": "curated", "client": "", "snippet": "A remessa saiu mais barata.", "similarity": 0.9}
    v = SimpleNamespace(cfg=cfg, search=lambda q, **kw: [dict(acerto)],
                        get_health_summary=lambda: {"total_notes": 1, "generated_notes": 0},
                        find_similar=lambda *a, **k: [dict(acerto)],
                        find_notes=lambda *a, **k: [{"path": "Notes/rota.md", "title": "Rota de câmbio"}])
    monkeypatch.setattr(server, "_vault", v)
    monkeypatch.setattr(server, "_engine", SimpleNamespace(cfg=cfg))
    monkeypatch.setattr(server.busca_hibrida, "aplicavel", lambda *a, **k: False)
    return v


def test_search_vault_devolve_o_acento_sem_escape(servidor):
    bruto = asyncio.run(server.search_vault(query="câmbio", scope="all"))
    assert "câmbio" in bruto and "\\u00e2" not in bruto
    assert json.loads(bruto)["sources"][0]["title"] == "Rota de câmbio"


def test_vizinhas_devolvem_o_acento_sem_escape(servidor):
    bruto = server.vault_find_similar(note_name="rota")
    assert "câmbio" in bruto and "\\u00e2" not in bruto


def test_busca_de_nome_devolve_o_acento_sem_escape(servidor):
    bruto = server.vault_find_notes(query="rota")
    assert "câmbio" in bruto and "\\u00e2" not in bruto
