"""A cascata das ultimas chamadas MCP (painel_chamadas; GET /api/calls).

O livro grava a hora do FIM de cada chamada; a cascata calcula o comeco (fim menos a duracao). O relogio entra por
argumento (`agora`) e as horas gravadas sao explicitas, para o teste nao depender do relogio de parede.
"""
from __future__ import annotations

import http.client
import json
import threading
import time
from pathlib import Path

import pytest

from delegation_core import dashboard_api, livro_mcp, painel_chamadas
from delegation_core.livro.caixa import LivroCaixa
from delegation_core.servidor_http import ServidorHTTP
from tests._dashboard_auth import AUTH

RAIZ = Path(__file__).resolve().parents[1]
AGORA = 1_800_000_000.0


@pytest.fixture
def lv(monkeypatch, tmp_path):
    caixa = LivroCaixa(str(tmp_path / "livro.sqlite3"))
    monkeypatch.setattr(livro_mcp, "livro", lambda cfg: caixa)
    yield caixa
    caixa.fechar()


def _lancar(caixa, fim_ha_s, ferramenta, segundos, erro="", cliente="claude-code"):
    caixa.registrar(ferramenta, segundos, 10, 100, cliente=cliente, erro=erro, em=AGORA - fim_ha_s)


def test_comeco_e_fim_de_cada_chamada_em_ordem(lv):
    _lancar(lv, 100, "search_vault", 2.0)
    _lancar(lv, 50, "read_note", 0.5, erro="not_found")
    _lancar(lv, 10, "ask_vault", 9.0)
    r = painel_chamadas.chamadas(None, minutos=30, agora=AGORA)
    assert [c["ferramenta"] for c in r["chamadas"]] == ["search_vault", "read_note", "ask_vault"]
    primeira = r["chamadas"][0]
    assert primeira["fim_ha_s"] == 100 and primeira["inicio_ha_s"] == 102
    assert r["chamadas"][2]["inicio_ha_s"] == 19 and r["chamadas"][2]["fim_ha_s"] == 10
    assert r["janela_s"] == 102 and r["com_erro"] == 1 and r["cortado"] is False


def test_janela_e_limite(lv):
    _lancar(lv, 40 * 60, "velha", 1.0)
    for i in range(5):
        _lancar(lv, 60 - i, f"f{i}", 0.1)
    r = painel_chamadas.chamadas(None, minutos=30, limite=3, agora=AGORA)
    assert [c["ferramenta"] for c in r["chamadas"]] == ["f2", "f3", "f4"] and r["cortado"] is True


def test_exatamente_o_limite_nao_e_cortado(lv):
    for i in range(3):
        _lancar(lv, 60 - i, f"f{i}", 0.1)
    r = painel_chamadas.chamadas(None, minutos=30, limite=3, agora=AGORA)
    assert [c["ferramenta"] for c in r["chamadas"]] == ["f0", "f1", "f2"] and r["cortado"] is False


def test_livro_desligado(monkeypatch):
    monkeypatch.setattr(livro_mcp, "livro", lambda cfg: None)
    assert painel_chamadas.chamadas(None)["error_type"] == "disabled"


@pytest.fixture
def porta(lv):
    srv = ServidorHTTP(("127.0.0.1", 0), dashboard_api._Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def _get(porta, caminho):
    conn = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
    conn.request("GET", caminho, headers=AUTH)
    res = conn.getresponse()
    corpo = json.loads(res.read())
    conn.close()
    return res.status, corpo


def test_rota_e_tela(lv, porta):
    lv.registrar("search_vault", 1.0, 10, 100, cliente="claude-code", em=time.time() - 5)
    status, r = _get(porta, "/api/calls?minutes=5")
    assert status == 200 and [c["ferramenta"] for c in r["chamadas"]] == ["search_vault"]
    assert _get(porta, "/api/calls?minutes=muitos")[0] == 400
    html = (RAIZ / "dashboard" / "src" / "index.html").read_text(encoding="utf-8")
    js = (RAIZ / "dashboard" / "src" / "main.js").read_text(encoding="utf-8")
    assert 'id="vigia-chamadas"' in html and 'apiGet("/api/calls?minutes=30&limit=80")' in js
