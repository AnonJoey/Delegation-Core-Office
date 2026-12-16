"""A API do painel, estaticos e /grimstone/ respondem na porta do MCP quando dashboard_behind_mcp=true."""
from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastmcp import FastMCP
from starlette.testclient import TestClient

from delegation_core import painel_na_porta_do_mcp as painel


class _PainelFalso(BaseHTTPRequestHandler):
    """Devolve o que recebeu: metodo, caminho com a query, Authorization, Origin e corpo."""

    def log_message(self, *a):
        pass

    def _eco(self):
        n = int(self.headers.get("Content-Length") or 0)
        corpo = json.dumps({"metodo": self.command, "caminho": self.path,
                            "auth": self.headers.get("Authorization"), "origin": self.headers.get("Origin"),
                            "corpo": self.rfile.read(n).decode() if n else ""}).encode()
        self.send_response(401 if self.headers.get("Authorization") != "Bearer certo" else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("X-Do-Painel", "sim")
        self.end_headers()
        self.wfile.write(corpo)

    do_GET = do_POST = do_OPTIONS = _eco


@pytest.fixture
def porta_do_painel():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _PainelFalso)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def _cliente(porta: int) -> TestClient:
    mcp = FastMCP("teste")

    @mcp.tool()
    def ping() -> str:
        return "pong"

    painel.registrar(mcp, porta, prazo=5)
    return TestClient(mcp.http_app(path="/mcp"))


def test_get_com_query_e_token_chega_igual_ao_painel(porta_do_painel):
    r = _cliente(porta_do_painel).get("/api/vault/notes?folder=Fixes&limit=3",
                                      headers={"Authorization": "Bearer certo", "Origin": "tauri://localhost"})
    assert r.status_code == 200 and r.headers["x-do-painel"] == "sim"
    eco = r.json()
    assert eco == {"metodo": "GET", "caminho": "/api/vault/notes?folder=Fixes&limit=3", "auth": "Bearer certo",
                   "origin": "tauri://localhost", "corpo": ""}


def test_post_leva_o_corpo(porta_do_painel):
    r = _cliente(porta_do_painel).post("/api/config", content=b'{"engine_mode": "agent"}',
                                       headers={"Authorization": "Bearer certo"})
    assert r.json()["metodo"] == "POST" and r.json()["corpo"] == '{"engine_mode": "agent"}'


def test_sem_token_o_painel_recusa_e_a_recusa_volta_igual(porta_do_painel):
    """Repassar de 127.0.0.1 nao da privilegio: quem decide e o token, no painel."""
    r = _cliente(porta_do_painel).get("/api/status")
    assert r.status_code == 401 and r.json()["auth"] is None


def test_estaticos_e_grimstone_vao_ao_painel_e_o_mcp_continua_no_proprio_caminho(porta_do_painel):
    with _cliente(porta_do_painel) as c:
        assert c.get("/main.js", headers={"Authorization": "Bearer certo"}).json()["caminho"] == "/main.js"
        assert c.get("/grimstone", headers={"Authorization": "Bearer certo"}).json()["caminho"] == "/grimstone"
        assert c.get("/grimstone/fontes/fontes.css", headers={"Authorization": "Bearer certo"}).json()["caminho"] == "/grimstone/fontes/fontes.css"
        r = c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                 "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                            "clientInfo": {"name": "t", "version": "0"}}},
                   headers={"Accept": "application/json, text/event-stream"})
    assert r.status_code == 200 and "x-do-painel" not in r.headers and "teste" in r.text


def test_painel_fora_do_ar_vira_erro_tipado_e_repetivel():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        livre = s.getsockname()[1]
    r = _cliente(livre).get("/api/status", headers={"Authorization": "Bearer certo"})
    assert r.status_code == 502
    assert r.json()["error_type"] == "unavailable" and r.json()["retryable"] is True


def test_ignora_http_proxy_e_limita_corpo(porta_do_painel, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")
    r = _cliente(porta_do_painel).get("/api/status", headers={"Authorization": "Bearer certo"})
    assert r.status_code == 200
    grande = _cliente(porta_do_painel).post(
        "/api/config", content=b"x",
        headers={"Authorization": "Bearer certo", "Content-Length": str(painel._MAX_CORPO_BYTES + 1)},
    )
    assert grande.status_code == 413
