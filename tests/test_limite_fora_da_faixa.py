"""limit fora da faixa nas ferramentas que o passavam adiante sem conferir.

09/12/2026: cores_skills_search mandava o limit direto ao LIMIT do SQLite, onde -1
e "sem limite" (no banco do servidor, "test" casa 6.755 das 12.480 skills) e 0
devolve count 0, que se le como "nada achado". vault_find_similar e memory_query
tinham o mesmo caminho aberto. vault_health_detail cortava o ultimo item de cada
lista com limit negativo; 0 ali e pedido valido (so os totais).
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

import delegation_core.cores as cores
import delegation_core.server as server
from delegation_core.cores.agent_harness.db import get_connection
from delegation_core.cores.agent_harness.skills.registry import SkillsRegistry


@pytest.fixture
def banco_de_skills(tmp_path, monkeypatch):
    db = str(tmp_path / "skills.db")
    conn = get_connection(db)
    conn.executemany(
        "INSERT INTO skills (source_repo, title, rel_path, category, content, char_count) VALUES (?, ?, ?, ?, ?, ?)",
        [("repo", f"skill {i}", f"s/{i}.md", "teste", f"test numero {i}", 14) for i in range(60)])
    conn.commit()
    conn.close()
    reg = SkillsRegistry(db)
    monkeypatch.setattr(cores, "get_cores_bridge", lambda: SimpleNamespace(search_skills=reg.search))


@pytest.mark.parametrize("pedido, esperado", [(-1, 1), (0, 1), (5, 5), (1000, 50)])
def test_skills_search_limita_no_banco_de_verdade(banco_de_skills, pedido, esperado):
    r = json.loads(server.cores_skills_search("test", limit=pedido))
    assert r["count"] == esperado == len(r["results"])


def _captura(monkeypatch, **metodos):
    visto = {}

    def grava(nome, resposta):
        def f(*a, **k):
            visto[nome] = (a, k)
            return resposta
        return f
    fake = SimpleNamespace(cfg=SimpleNamespace(paperclip_memory_folder="Reference"),
                           **{n: grava(n, r) for n, r in metodos.items()})
    monkeypatch.setattr(server, "_vault", fake)
    return visto


@pytest.mark.parametrize("pedido, esperado", [(-1, 1), (0, 1), (5, 5), (999, 50)])
def test_find_similar_limita(monkeypatch, pedido, esperado):
    visto = _captura(monkeypatch, find_similar=[])
    server.vault_find_similar("nota", limit=pedido)
    assert visto["find_similar"][1]["limit"] == esperado


@pytest.mark.parametrize("pedido, esperado", [(None, 800), (0, 800), (-5, 800), (80, 80)])
def test_find_similar_passa_o_tamanho_do_trecho(monkeypatch, pedido, esperado):
    """O trecho era sempre de 800 caracteres: 38 vizinhas davam 40.773 caracteres (12/12/2026)."""
    visto = _captura(monkeypatch, find_similar=[])
    args = {} if pedido is None else {"snippet_chars": pedido}
    server.vault_find_similar("nota", **args)
    assert visto["find_similar"][1]["snippet_chars"] == esperado


def test_find_similar_pede_a_busca_com_o_trecho_dito(tmp_path):
    from delegation_core.vault import VaultManager
    nota = tmp_path / "Fixes" / "a.md"
    nota.parent.mkdir()
    nota.write_text("texto da nota", encoding="utf-8")
    pedidos = []

    def busca(q, limit, snippet_chars=800):
        pedidos.append(snippet_chars)
        return [{"path": "Fixes/b.md", "similarity": 0.9, "snippet": "x" * snippet_chars}]
    falso = SimpleNamespace(_ensure_ready=lambda: None, collection=object(), cfg=SimpleNamespace(vault=tmp_path),
                            find_notes_by_stem=lambda nome: [nota], search=busca)
    assert len(VaultManager.find_similar(falso, "a", limit=5, snippet_chars=80)[0]["snippet"]) == 80
    VaultManager.find_similar(falso, "a", limit=5)
    assert pedidos == [80, 800]


@pytest.mark.parametrize("pedido, esperado", [(-1, 0), (0, 0), (7, 7)])
def test_health_detail_aceita_zero_e_recusa_negativo(monkeypatch, pedido, esperado):
    visto = _captura(monkeypatch, health_detail={"limit": 0})
    asyncio.run(server.vault_health_detail(limit=pedido))
    assert visto["health_detail"][0] == (esperado,)


@pytest.mark.parametrize("pedido, esperado", [(-3, 1), (0, 1), (5, 5), (10_000, 50)])
def test_memory_query_limita_top_k(monkeypatch, pedido, esperado):
    _captura(monkeypatch)
    visto = {}

    def memoria(fn, scope, query, top_k, *resto, **k):
        visto["top_k"] = top_k
        return "{}"
    monkeypatch.setattr(server, "_memoria_paperclip", memoria)
    asyncio.run(server.memory_query({"user": "u"}, "q", top_k=pedido))
    assert visto["top_k"] == esperado


def test_find_similar_nao_passa_do_limit_quando_a_propria_nota_nao_vem(tmp_path):
    # A busca pede limit+1 para descontar a propria nota; quando ela nao vem entre os
    # resultados (o comeco do texto casa melhor com outra), sobravam limit+1.
    from delegation_core.vault import VaultManager
    nota = tmp_path / "Fixes" / "a.md"
    nota.parent.mkdir()
    nota.write_text("texto da nota", encoding="utf-8")
    hits = [{"path": f"Fixes/outra{i}.md", "similarity": 0.9} for i in range(6)]
    falso = SimpleNamespace(_ensure_ready=lambda: None, collection=object(), cfg=SimpleNamespace(vault=tmp_path),
                            find_notes_by_stem=lambda nome: [nota], search=lambda q, limit, **k: hits[:limit])
    assert len(VaultManager.find_similar(falso, "a", limit=5)) == 5
