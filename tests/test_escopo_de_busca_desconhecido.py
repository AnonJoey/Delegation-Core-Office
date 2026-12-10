"""Escopo de busca que a busca nao conhece e recusado, em vez de virar 'all' calado.

09/12/2026, no daemon do servidor gss: search_vault(scope='files') devolveu notas do
vault, sem nenhum arquivo ingerido, e a resposta dizia "scope": "files". O
VaultManager.search so filtra os escopos que conhece; o resto nao filtra nada.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

import delegation_core.server as server
from delegation_core.config import Config


class _VaultQueNaoPodeSerBuscado:
    def __init__(self, cfg, total=640, gerados=0):
        self.cfg = cfg
        self.buscas = []
        self._saude = {"total_notes": total, "generated_notes": gerados}

    def search(self, query, **kw):
        self.buscas.append(kw.get("scope"))
        return []

    def get_health_summary(self):
        return self._saude


@pytest.fixture
def fake(tmp_path, monkeypatch):
    cfg = Config(vault_path=str(tmp_path), search_threshold=0.0)
    monkeypatch.setattr(cfg, "route", lambda **k: "agent", raising=False)
    v = _VaultQueNaoPodeSerBuscado(cfg)
    monkeypatch.setattr(server, "_vault", v)
    monkeypatch.setattr(server, "_engine", SimpleNamespace(cfg=cfg))
    monkeypatch.setattr(server.busca_hibrida, "aplicavel", lambda *a, **k: False)
    return v


def _sv(**kw):
    return json.loads(asyncio.run(server.search_vault(query="placa de video", **kw)))


def test_escopo_desconhecido_e_recusado_sem_buscar(fake):
    r = _sv(scope="files")
    assert r["error_type"] == "invalid_input"
    assert "files" in r["error"] and "notes+external" in r["error"]
    assert fake.buscas == []


@pytest.mark.parametrize("escopo", ["notes", "external", "notes+external", "generated", "all", "Notes", " ALL "])
def test_os_escopos_conhecidos_chegam_a_busca_em_minusculas(fake, escopo):
    r = _sv(scope=escopo)
    assert "error_type" not in r
    assert fake.buscas == [escopo.strip().lower()]


def test_ask_vault_devolve_o_mesmo_erro(fake):
    r = json.loads(asyncio.run(server.ask_vault("placa de video", scope="arquivos")))
    assert r["error_type"] == "invalid_input" and fake.buscas == []


def test_cartao_com_escopo_desconhecido_nao_e_salvo(fake):
    r = json.loads(server.status_card_save("incidentes", "incidente aberto", scope="files"))
    assert r["error_type"] == "invalid_input"
    ok = json.loads(server.status_card_save("incidentes", "incidente aberto", scope="ALL"))
    assert ok["status"] == "ok" and ok["card"]["scope"] == "all"
    assert json.loads(server.status_card_save("outros", "x"))["card"]["scope"] == ""


def test_padrao_configurado_desconhecido_segue_o_vault_e_aparece_no_capabilities(fake):
    fake.cfg.default_search_scope = "files"
    assert server._default_scope() == "all"          # 640 notas, nenhum artigo gerado
    _sv()
    assert fake.buscas == ["all"]
    rel = json.loads(asyncio.run(server.capabilities()))
    texto = json.dumps(rel)
    assert "'files'" in texto and "is not a search scope" in texto


def test_padrao_configurado_conhecido_vale_e_em_minusculas(fake):
    fake.cfg.default_search_scope = "Notes"
    assert server._default_scope() == "notes"
