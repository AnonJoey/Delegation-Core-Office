"""Todo servidor HTTP do pacote escuta com a fila do sistema, nao com a de 5 do socketserver.

Medido em 13/12/2026 no PC: 12 clientes ao mesmo tempo com prazo de conexao de 0,25 s perdem
14 de 360 conexoes com a fila de 5 e nenhuma com a de 128 (servidor_http.py conta o resto).
"""
from __future__ import annotations

import ast
import socket
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from delegation_core.servidor_http import ServidorHTTP

SRC = Path(__file__).resolve().parents[1] / "src" / "delegation_core"
CONSTRUTORES = {"ThreadingHTTPServer", "HTTPServer"}


def test_o_listen_recebe_a_fila_do_sistema():
    srv = ServidorHTTP(("127.0.0.1", 0), BaseHTTPRequestHandler, bind_and_activate=False)
    pedidos = []

    class Escuta:
        def listen(self, n):
            pedidos.append(n)

    real, srv.socket = srv.socket, Escuta()
    try:
        srv.server_activate()
    finally:
        srv.socket = real
        srv.server_close()
    assert pedidos == [socket.SOMAXCONN] and socket.SOMAXCONN >= 128


def _nome(no) -> str:
    return no.attr if isinstance(no, ast.Attribute) else no.id if isinstance(no, ast.Name) else ""


def _servidores_com_a_fila_de_5() -> list[str]:
    """Construcao direta de ThreadingHTTPServer/HTTPServer, ou subclasse deles sem `request_queue_size`.

    Uma subclasse com a propria fila tambem vale (no fork, os servicos que rodam soltos fazem assim)."""
    achados = []
    for arq in sorted(SRC.rglob("*.py")):
        rel = arq.relative_to(SRC).as_posix()
        if rel == "servidor_http.py" or rel.startswith("graph/"):
            continue
        for no in ast.walk(ast.parse(arq.read_text(encoding="utf-8"))):
            if isinstance(no, ast.Call) and _nome(no.func) in CONSTRUTORES:
                achados.append(f"{rel}:{no.lineno}")
            elif isinstance(no, ast.ClassDef) and any(_nome(b) in CONSTRUTORES for b in no.bases):
                fila = any(isinstance(c, ast.Assign) and any(_nome(alvo) == "request_queue_size" for alvo in c.targets)
                           for c in no.body)
                if not fila:
                    achados.append(f"{rel}:{no.lineno} (classe {no.name} sem request_queue_size)")
    return achados


def test_nenhum_servidor_do_pacote_nasce_com_a_fila_de_5():
    achados = _servidores_com_a_fila_de_5()
    assert not achados, f"use delegation_core.servidor_http.ServidorHTTP no lugar de: {achados}"


TESTES = Path(__file__).resolve().parent


def _api_local_com_a_fila_de_5_nos_testes() -> list[str]:
    """Servidor de teste montado com `dashboard_api._Handler` direto de ThreadingHTTPServer/HTTPServer."""
    achados = []
    for arq in sorted(TESTES.rglob("*.py")):
        arvore = ast.parse(arq.read_text(encoding="utf-8"))
        # `from http.server import ThreadingHTTPServer as Outro` tambem conta.
        nomes = CONSTRUTORES | {a.asname for no in ast.walk(arvore) if isinstance(no, ast.ImportFrom)
                                and no.module == "http.server" for a in no.names
                                if a.name in CONSTRUTORES and a.asname}
        for no in ast.walk(arvore):
            if not (isinstance(no, ast.Call) and _nome(no.func) in nomes):
                continue
            manipulador = no.args[1] if len(no.args) > 1 else next(
                (k.value for k in no.keywords if k.arg == "RequestHandlerClass"), None)
            if (isinstance(manipulador, ast.Attribute) and manipulador.attr == "_Handler"
                    and isinstance(manipulador.value, ast.Name) and manipulador.value.id == "dashboard_api"):
                achados.append(f"{arq.relative_to(TESTES).as_posix()}:{no.lineno}")
    return achados


def test_os_testes_sobem_a_api_local_com_o_servidor_do_daemon():
    """O teste dos 24 clientes do cliente fino subia a API com a fila de 5, que o daemon ja nao usa."""
    achados = _api_local_com_a_fila_de_5_nos_testes()
    assert not achados, f"suba a API local dos testes com ServidorHTTP, como o daemon: {achados}"
