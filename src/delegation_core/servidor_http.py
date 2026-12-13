"""O servidor HTTP com a fila de conexoes do tamanho que o sistema deixa.

`ThreadingHTTPServer` herda de `socketserver.TCPServer` uma fila de 5 conexoes ("The default
value is usually 5", na documentacao do socketserver; o Python 3.15 trocou esse padrao para
`socket.SOMAXCONN`). Com a fila cheia, a conexao seguinte e recusada ou fica sem resposta ate
o cliente reenviar o pedido, o que estoura qualquer prazo curto de conexao.

Medido em 13/12/2026 no PC (Linux, 24 nucleos), com 12 clientes ao mesmo tempo, prazo de
conexao de 0,25 s (o do cliente fino do Office) e um servidor que segura o GIL em cada
pedido: 14 de 360 conexoes falharam com a fila de 5 e 0 de 360 com a de 128; com 48
clientes, 105 de 240 contra 0. Isso derrubava, de vez em quando, o teste dos 24 clientes do
cliente fino no CI do Windows (23 de 24 saidas guardadas, no PR 108).
"""
from __future__ import annotations

import socket
from http.server import ThreadingHTTPServer


class ServidorHTTP(ThreadingHTTPServer):
    """`ThreadingHTTPServer` com a fila de `socket.SOMAXCONN` (o kernel corta no limite dele)."""

    request_queue_size = socket.SOMAXCONN
