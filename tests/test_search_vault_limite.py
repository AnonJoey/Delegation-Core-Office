"""search_vault com limit abaixo de 1 e snippet_chars negativo.

29/12/2026: com 12 notas que casavam, limit=0 e limit=-1 respondiam "No results above
similarity threshold." (a camada hibrida saia do laco em `len(saida) >= limit` antes de
guardar o primeiro acerto). Com since/until o corte era `[:limit]`: limit=-1 devolvia todas
menos a ultima, e limit=0 nenhuma, com a nota mandando alargar a data. snippet_chars
negativo cortava o trecho ate ficar vazio. O comentario de vault_list_notes ja dizia
"como em search_vault: abaixo de 1 vira 1".

VaultManager de verdade sobre o indice SQLite, com embedder falso.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core import vault as vault_mod
from delegation_core.config import Config
from delegation_core.vault import VaultManager
from tests.test_indice_sqlite_vault import _Embedder


@pytest.fixture(params=[True, False], ids=["hibrida", "densa"])
def buscar(request, tmp_path, monkeypatch):
    raiz = tmp_path / "vault"
    (raiz / "Decisions").mkdir(parents=True)
    for d in range(1, 13):
        (raiz / "Decisions" / f"2026-12-{d:02d}-nota{d}.md").write_text(
            f"---\ntitle: Nota {d}\n---\n# Nota {d}\n\nteto do bolsao no contrato numero {d}.\n", encoding="utf-8")
    cfg = Config(vault_path=str(raiz), vault_folders=["Decisions"], index_backend="sqlite",
                 embed_device="cpu", engine_mode="agent", busca_hibrida=request.param,
                 search_threshold=0.0)  # o embedder falso da similaridade baixa: sem corte, a densa devolve as 12
    monkeypatch.setattr(vault_mod, "make_bge_embedding_function", lambda *a, **k: _Embedder())
    vm = VaultManager(cfg)
    vm.reindex_vault(force=True)
    monkeypatch.setattr(server, "_vault", vm)
    monkeypatch.setattr(server, "_engine", SimpleNamespace(cfg=cfg))

    def _buscar(**kw):
        return json.loads(asyncio.run(server.search_vault(query="teto do bolsao", **kw)))
    return _buscar


@pytest.mark.parametrize("pedido, esperado", [(0, 1), (-1, 1), (-50, 1), (1, 1), (3, 3)])
def test_limit_abaixo_de_um_vira_um(buscar, pedido, esperado):
    r = buscar(limit=pedido)
    assert len(r["sources"]) == esperado, r.get("summary")


@pytest.mark.parametrize("pedido, esperado", [(0, 1), (-1, 1), (3, 3)])
def test_limit_abaixo_de_um_vira_um_tambem_com_data(buscar, pedido, esperado):
    r = buscar(limit=pedido, since="2026-12-01")
    assert len(r["sources"]) == esperado, r.get("note")


def test_limit_acima_do_que_ha_devolve_o_que_ha(buscar):
    assert len(buscar(limit=1000)["sources"]) == 12


@pytest.mark.parametrize("pedido", [-5, -1, 0])
def test_snippet_chars_abaixo_de_um_e_o_padrao(buscar, pedido):
    r = buscar(limit=2, snippet_chars=pedido)
    assert all("teto do bolsao" in h["snippet"] for h in r["sources"]), [h["snippet"] for h in r["sources"]]


def test_snippet_chars_positivo_continua_cortando(buscar):
    assert all(len(h["snippet"]) <= 10 for h in buscar(limit=2, snippet_chars=10)["sources"])
