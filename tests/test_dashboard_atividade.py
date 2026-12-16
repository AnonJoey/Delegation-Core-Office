"""A rota do mapa de atividade (GET /api/vault/activity) e a tela que a desenha. O calculo esta em
test_painel_atividade.py; aqui, o caminho HTTP com o token e a ligacao na tela Instance."""
from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path

import pytest

from delegation_core import dashboard_api, historico_vault
from delegation_core.historico import Historico
from delegation_core.servidor_http import ServidorHTTP
from tests._dashboard_auth import AUTH

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture
def porta(monkeypatch, tmp_path):
    h = Historico(tmp_path / "hist")
    h.registrar("a.md", "a1", origem="varredura")
    h.registrar("a.md", "a2", origem="agente:s1")
    monkeypatch.setattr(historico_vault, "abrir", lambda cfg: h)
    srv = ServidorHTTP(("127.0.0.1", 0), dashboard_api._Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()
    h.fechar()


def _get(porta, caminho):
    conn = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
    conn.request("GET", caminho, headers=AUTH)
    res = conn.getresponse()
    corpo = json.loads(res.read())
    conn.close()
    return res.status, corpo


def test_rota_conta_a_versao_do_agente(porta):
    status, r = _get(porta, "/api/vault/activity?weeks=2")
    assert status == 200 and r["semanas"] == 2
    assert r["total"] == {"agentes": 1, "outras": 0} and r["fora_da_conta"]["primeira_varredura"] == 1


def test_rota_recusa_semanas_que_nao_sao_numero(porta):
    status, r = _get(porta, "/api/vault/activity?weeks=muitas")
    assert status == 400 and r["error_type"] == "invalid_input"


def test_historico_desligado_e_estado_da_tela(monkeypatch, porta):
    monkeypatch.setattr(historico_vault, "abrir", lambda cfg: None)
    status, r = _get(porta, "/api/vault/activity")
    assert status == 200 and r["error_type"] == "disabled"


def test_tela_instance_desenha_o_mapa():
    html = (RAIZ / "dashboard" / "src" / "index.html").read_text(encoding="utf-8")
    js = (RAIZ / "dashboard" / "src" / "main.js").read_text(encoding="utf-8")
    assert 'id="instancia-atividade"' in html
    assert 'apiGet("/api/vault/activity?weeks=26")' in js
    corpo = js[js.index("async function refreshInstancia("):]
    assert "carregarAtividade();" in corpo[:200]
