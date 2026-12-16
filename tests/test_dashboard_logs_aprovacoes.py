"""As telas Logs e Approvals waiting (GET /api/logs, GET /api/approvals), por HTTP, com o token.

A tela de logs le os mesmos arquivos que a ferramenta `logs`, com os segredos cobertos e o token do servidor entre
eles. A de aprovacoes so le: aprovar fica na linha de comando, porque a API do painel aceita o mesmo token que os
clientes MCP tem.
"""
from __future__ import annotations

import http.client
import json
import re
import threading
from pathlib import Path

import pytest

from delegation_core import dashboard_api
from delegation_core.config import Config
from delegation_core.servidor_http import ServidorHTTP
from tests._dashboard_auth import AUTH, TOKEN

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture
def api(monkeypatch, tmp_path):
    import delegation_core.config as config_mod
    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_mod, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(dashboard_api, "_cfg", Config(vault_path=str(tmp_path / "vault")))
    srv = ServidorHTTP(("127.0.0.1", 0), dashboard_api._Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], tmp_path
    srv.shutdown()
    srv.server_close()


def _pedir(porta, metodo, caminho):
    conn = http.client.HTTPConnection("127.0.0.1", porta, timeout=5)
    conn.request(metodo, caminho, body=b"{}" if metodo == "POST" else None,
                 headers={**AUTH, "Content-Type": "application/json"})
    res = conn.getresponse()
    corpo = res.read()
    conn.close()
    return res.status, corpo


def _log(pasta: Path):
    (pasta / "server.log").write_text("\n".join([
        "2026-12-15 01:00:00,000 [INFO] daemon up",
        f"2026-12-15 01:00:01,000 [INFO] client sent Authorization: Bearer {TOKEN}",
        f"2026-12-15 01:00:01,500 [INFO] wrote config with server_token {TOKEN} in it",
        "2026-12-15 01:00:02,000 [INFO] HTTP Request: GET /api/status",
        "2026-12-15 01:00:03,000 [WARNING] index slow",
        "2026-12-15 01:00:04,000 [ERROR] reindex failed",
    ]) + "\n", encoding="utf-8")


def test_logs_cobre_o_token_e_tira_o_ruido(api):
    porta, pasta = api
    _log(pasta)
    status, corpo = _pedir(porta, "GET", "/api/logs?source=server&lines=50")
    d = json.loads(corpo)
    assert status == 200 and d["existe"] is True
    assert TOKEN.encode() not in corpo
    assert sum(d["segredos_cobertos"].values()) >= 1
    assert not any("HTTP Request" in l for l in d["linhas"]), "ruido por pedido sem noise=1"
    assert len(d["linhas"]) == 5 and "server" in d["fontes"]


def test_logs_filtra_por_nivel_e_por_texto(api):
    porta, pasta = api
    _log(pasta)
    d = json.loads(_pedir(porta, "GET", "/api/logs?source=server&level=warning")[1])
    assert [l.split("] ")[1] for l in d["linhas"]] == ["index slow", "reindex failed"]
    d = json.loads(_pedir(porta, "GET", "/api/logs?source=server&grep=reindex")[1])
    assert len(d["linhas"]) == 1
    d = json.loads(_pedir(porta, "GET", "/api/logs?source=server&noise=1")[1])
    assert any("HTTP Request" in l for l in d["linhas"])


def test_logs_recusa_fonte_e_numero_errados(api):
    porta, _ = api
    status, corpo = _pedir(porta, "GET", "/api/logs?source=../../etc/passwd")
    assert status == 400 and "server" in json.loads(corpo)["sources"]
    assert _pedir(porta, "GET", "/api/logs?lines=muitas")[0] == 400


def test_logs_de_arquivo_que_ainda_nao_existe(api):
    porta, _ = api
    d = json.loads(_pedir(porta, "GET", "/api/logs?source=reindex")[1])
    assert d["existe"] is False and d["linhas"] == []


def test_aprovacoes_lista_o_pedido_pendente(api):
    from delegation_core.governanca import Aprovacoes
    porta, pasta = api
    ok, pedido = Aprovacoes(pasta / "approvals.json").consumir_ou_pedir("claude-code", "vault_forget_note",
                                                                        {"note_name": "x"})
    assert ok is False
    status, corpo = _pedir(porta, "GET", "/api/approvals")
    d = json.loads(corpo)
    assert status == 200 and d["count"] == 1
    assert d["requests"][0]["id"] == pedido["id"] and d["requests"][0]["tool"] == "vault_forget_note"
    assert _pedir(porta, "GET", "/api/approvals?status=nada")[0] == 400


def test_o_painel_nao_aprova(api):
    """Nenhuma rota do painel decide um pedido: o agente tem o mesmo token."""
    from delegation_core.governanca import Aprovacoes
    porta, pasta = api
    _, pedido = Aprovacoes(pasta / "approvals.json").consumir_ou_pedir("claude-code", "vault_forget_note", {})
    for caminho in ("/api/approvals", "/api/approvals/approve", f"/api/approvals/{pedido['id']}/approve"):
        assert _pedir(porta, "POST", caminho)[0] == 404
    assert Aprovacoes(pasta / "approvals.json").listar("pending")[0]["id"] == pedido["id"]
    fonte = (RAIZ / "src" / "delegation_core" / "dashboard_api.py").read_text(encoding="utf-8")
    assert ".decidir(" not in fonte
    js = (RAIZ / "dashboard" / "src" / "main.js").read_text(encoding="utf-8")
    assert 'apiPost("/api/approvals' not in js


def test_telas_ligadas():
    html = (RAIZ / "dashboard" / "src" / "index.html").read_text(encoding="utf-8")
    js = (RAIZ / "dashboard" / "src" / "main.js").read_text(encoding="utf-8")
    assert 'data-tab="logs"' in html and 'id="tab-logs"' in html and 'id="vigia-aprovacoes"' in html
    assert 'if (name === "logs") refreshLogs();' in js
    corpo = js[js.index("async function refreshLogs("):]
    corpo = corpo[:corpo.index("\n}\n")]
    assert "Object.values(r.segredos_cobertos" in corpo and "${r.segredos_cobertos}" not in corpo
    corpo = js[js.index("async function carregarAprovacoes("):]
    corpo = corpo[:corpo.index("\n}\n")]
    assert "escapeHtml(p.args_preview" not in corpo and "JSON.stringify(x)" in corpo
    assert "apiGet(`/api/logs?${q}`)" in js and 'apiGet("/api/approvals?status=pending")' in js
    from delegation_core import registros
    opcoes = set(re.findall(r'<option value="([a-z_]+)">',
                            html[html.index('id="logs-fonte"'):html.index("</select>", html.index('id="logs-fonte"'))]))
    assert opcoes == set(registros.FONTES)
