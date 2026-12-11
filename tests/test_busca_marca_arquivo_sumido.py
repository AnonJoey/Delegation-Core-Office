"""Acerto de arquivo ingerido que saiu do disco vem com source_missing.

09/12/2026, daemon do servidor gss: search_vault(scope='external') devolveu cinco
acertos, dois deles de arquivos ja apagados, sem marca nenhuma. O texto vinha do
indice; o caminho nao abria.
"""
from __future__ import annotations

import asyncio
import json
import os
from types import SimpleNamespace

import delegation_core.server as server
from delegation_core import referencias_vault
from delegation_core.config import Config


def _acertos(tmp_path):
    fica = tmp_path / "fora" / "fica.txt"
    fica.parent.mkdir()
    fica.write_text("continua no disco")
    sumiu = tmp_path / "fora" / "sumiu.txt"
    nota = tmp_path / "vault" / "Fixes" / "a.md"
    nota.parent.mkdir(parents=True)
    nota.write_text("# Nota\n\nsem caminho citado\n")
    return [
        {"path": str(sumiu), "kind": "external", "similarity": 0.5},
        {"path": str(fica), "kind": "external", "similarity": 0.4},
        {"path": "Fixes/a.md", "kind": "note", "similarity": 0.3},
    ]


def test_so_o_externo_apagado_ganha_a_marca(tmp_path):
    cfg = Config(vault_path=str(tmp_path / "vault"))
    hits = _acertos(tmp_path)
    referencias_vault.marcar_mortas(cfg, hits)
    assert [h.get("source_missing") for h in hits] == [True, None, None]


def test_desligado_nao_marca(tmp_path):
    cfg = Config(vault_path=str(tmp_path / "vault"), referencias_enabled=False)
    hits = _acertos(tmp_path)
    referencias_vault.marcar_mortas(cfg, hits)
    assert not any("source_missing" in h for h in hits)


def test_search_vault_entrega_a_marca(tmp_path, monkeypatch):
    cfg = Config(vault_path=str(tmp_path / "vault"), search_threshold=0.0)
    monkeypatch.setattr(cfg, "route", lambda **k: "agent", raising=False)
    hits = _acertos(tmp_path)
    vault = SimpleNamespace(cfg=cfg, search=lambda q, **kw: [dict(h, title="t", snippet="s") for h in hits],
                            get_health_summary=lambda: {"total_notes": 1, "generated_notes": 0})
    monkeypatch.setattr(server, "_vault", vault)
    monkeypatch.setattr(server, "_engine", SimpleNamespace(cfg=cfg))
    monkeypatch.setattr(server.busca_hibrida, "aplicavel", lambda *a, **k: False)
    r = json.loads(asyncio.run(server.search_vault(query="qualquer", scope="all", limit=5)))
    # O caminho do arquivo externo e o do sistema (barra invertida no Windows); o basename de la corta pelas duas.
    marcados = {os.path.basename(s["path"]): s.get("source_missing") for s in r["sources"]}
    assert marcados == {"sumiu.txt": True, "fica.txt": None, "a.md": None}
