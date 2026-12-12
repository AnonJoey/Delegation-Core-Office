"""vault_find_notes devolve 10 notas por padrão e diz quando havia mais (`truncated`).

O padrão era 30 e a resposta não dizia se o corte tinha deixado nota de fora. No livro de
chamadas do servidor gss, de 10 a 12/12/2026: 18 chamadas, média de 3.011 caracteres,
máximo de 9.369, para quem em geral já sabe o nome da nota.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import delegation_core.server as server


def _cofre(n):
    notas = [{"title": f"Nota {i}", "date": "", "path": f"Notes/nota-{i}.md", "size_bytes": 10, "match_rank": 2}
             for i in range(n)]
    pedidos = []

    def find_notes(query, limit=30):
        pedidos.append(limit)
        return notas[:limit]
    return SimpleNamespace(find_notes=find_notes), pedidos


def test_padrao_e_10_e_diz_que_havia_mais(monkeypatch):
    cofre, _ = _cofre(25)
    monkeypatch.setattr(server, "_vault", cofre)
    r = json.loads(server.vault_find_notes(query="nota"))
    assert r["count"] == 10 and len(r["results"]) == 10 and r["truncated"] is True


@pytest.mark.parametrize("total,limite,cortou", [(12, 12, False), (13, 12, True), (3, 10, False)])
def test_truncated_so_quando_sobrou_nota(monkeypatch, total, limite, cortou):
    cofre, _ = _cofre(total)
    monkeypatch.setattr(server, "_vault", cofre)
    r = json.loads(server.vault_find_notes(query="nota", limit=limite))
    assert r["truncated"] is cortou and r["count"] == min(total, limite) == len(r["results"])


def test_pede_um_a_mais_so_para_saber_se_sobrou(monkeypatch):
    cofre, pedidos = _cofre(50)
    monkeypatch.setattr(server, "_vault", cofre)
    server.vault_find_notes(query="nota", limit=7)
    assert pedidos == [8]
