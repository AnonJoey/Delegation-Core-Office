"""Todo POST termina com o corpo lido, mesmo quando a resposta sai antes de uma rota ler.

Fechar o socket com bytes do corpo ainda no buffer faz o outro lado receber um reset, e no Windows o cliente
falha ao ler a resposta que ja tinha chegado (WinError 10053): o 404 de um POST para rota inexistente caiu assim
uma vez no CI do Windows. Pela rede o reset depende de tempo; aqui o handler roda sobre um buffer em memoria e o
teste confere quanto do corpo ficou sem ler.
"""
from __future__ import annotations

import io

import pytest

from delegation_core import dashboard_api
from tests._dashboard_auth import AUTH

CORPO = b'{"qualquer": "coisa"}'


def _rodar_post(caminho: str, cabecalhos: dict) -> tuple[io.BytesIO, bytes]:
    h = dashboard_api._Handler.__new__(dashboard_api._Handler)
    h.rfile = io.BytesIO(CORPO)
    h.wfile = io.BytesIO()
    h.path = caminho
    h.command = "POST"
    h.request_version = "HTTP/1.1"
    h.requestline = f"POST {caminho} HTTP/1.1"
    h.client_address = ("127.0.0.1", 0)
    h.close_connection = True
    h.headers = {"Content-Length": str(len(CORPO)), "Content-Type": "application/json", **cabecalhos}
    h.do_POST()
    return h.rfile, h.wfile.getvalue()


@pytest.mark.parametrize("caminho, cabecalhos, status", [
    ("/api/rota-que-nao-existe", AUTH, b" 404 "),
    ("/api/approvals/approve", AUTH, b" 404 "),
    ("/api/rota-que-nao-existe", {}, b" 401 "),
])
def test_resposta_antes_da_rota_ler_ainda_le_o_corpo(caminho, cabecalhos, status):
    rfile, resposta = _rodar_post(caminho, cabecalhos)
    assert status in resposta.split(b"\r\n", 1)[0]
    assert rfile.tell() == len(CORPO)


def test_rota_que_le_o_corpo_nao_le_de_novo(monkeypatch, tmp_path):
    import delegation_core.config as config_mod
    from delegation_core.config import Config
    monkeypatch.setattr(config_mod, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config_mod, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(dashboard_api, "_cfg", Config(vault_path=str(tmp_path / "vault")))
    lidos = []
    original = dashboard_api._Handler._drain_body
    monkeypatch.setattr(dashboard_api._Handler, "_drain_body", lambda self, n: lidos.append(n) or original(self, n))
    rfile, resposta = _rodar_post("/api/config/update", AUTH)
    assert b" 200 " in resposta.split(b"\r\n", 1)[0]
    assert rfile.tell() == len(CORPO)
    assert lidos == []
