"""Argumento errado numa ferramenta MCP volta como `invalid_input`, com os argumentos aceitos e sem os valores.

A validacao do fastmcp roda antes da ferramenta; o que chegava ao cliente era o
texto do pydantic, que repete o dicionario de argumentos inteiro e nao diz quais
a ferramenta aceita. O `ErroTipadoMiddleware` troca isso pelo envelope do pacote
`erros` (ver o docstring do modulo para os numeros do livro-caixa).
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from fastmcp import Client, FastMCP

from delegation_core import livro_mcp
from delegation_core.erro_tipado_mcp import ErroTipadoMiddleware, argumentos_aceitos

SEGREDO = "texto-que-nao-pode-voltar-7f3a"


def _app(*middlewares):
    app = FastMCP("t")

    @app.tool()
    def anotar(note_name: str, append_content: str, expected_hash: str = "") -> str:
        return json.dumps({"ok": True})

    @app.tool()
    def contar(limit: int = 5, folder: str | None = None) -> str:
        return json.dumps({"n": limit})

    @app.tool()
    def quebra(x: str) -> str:
        raise ValueError("falha de dentro da ferramenta")

    for m in middlewares:
        app.add_middleware(m)
    return app


def _chamar(app, nome, args):
    async def roda():
        async with Client(app) as c:
            return await c.call_tool(nome, args, raise_on_error=False)
    return asyncio.run(roda())


def test_nome_errado_diz_o_que_sobrou_o_que_faltou_e_o_que_a_ferramenta_aceita():
    r = _chamar(_app(ErroTipadoMiddleware()), "anotar", {"note_name": "x", "content": SEGREDO})
    assert r.is_error, "a ferramenta nem rodou: a chamada segue marcada como erro"
    d = json.loads(r.content[0].text)
    assert d["error_type"] == "invalid_input" and d["retryable"] is False
    assert d["error"].startswith("invalid arguments for anotar: ")
    assert "append_content: " in d["error"] and "content: " in d["error"]
    assert d["accepted_arguments"] == {"note_name": "string, required", "append_content": "string, required",
                                       "expected_hash": 'string, default ""'}


def test_o_valor_passado_nao_volta_na_resposta():
    r = _chamar(_app(ErroTipadoMiddleware()), "anotar", {"note_name": "x", "content": SEGREDO})
    assert SEGREDO not in r.content[0].text
    assert "input_value" not in r.content[0].text and "errors.pydantic.dev" not in r.content[0].text


def test_tipo_errado_tambem_e_entrada_invalida_pelo_nome_do_argumento():
    r = _chamar(_app(ErroTipadoMiddleware()), "contar", {"limit": "muitos"})
    d = json.loads(r.content[0].text)
    assert d["error_type"] == "invalid_input" and d["error"].startswith("invalid arguments for contar: limit: ")
    assert d["accepted_arguments"] == {"limit": "integer, default 5", "folder": "string/null, default null"}


def test_falha_de_dentro_da_ferramenta_nao_vira_erro_de_argumento():
    r = _chamar(_app(ErroTipadoMiddleware()), "quebra", {"x": "a"})
    assert r.is_error and "accepted_arguments" not in r.content[0].text


def test_chamada_certa_passa_intacta():
    r = _chamar(_app(ErroTipadoMiddleware()), "anotar", {"note_name": "x", "append_content": "y"})
    assert not r.is_error and json.loads(r.content[0].text) == {"ok": True}


def test_livro_caixa_conta_o_erro_pelo_tipo_do_envelope(tmp_path):
    cfg = SimpleNamespace(vault=tmp_path, livro_enabled=True, livro_path=str(tmp_path / "l.sqlite3"))
    livro_mcp._LIVROS.clear()
    try:
        _chamar(_app(livro_mcp.LivroMiddleware(cfg), ErroTipadoMiddleware()), "anotar", {"note_name": "x"})
        import sqlite3
        linhas = sqlite3.connect(cfg.livro_path).execute("select ferramenta, erro from chamadas").fetchall()
        assert linhas == [("anotar", "invalid_input")]
    finally:
        livro_mcp._LIVROS.clear()


def test_argumentos_aceitos_pelo_esquema():
    esquema = {"required": ["a"], "properties": {
        "a": {"type": "string"}, "b": {"type": "integer", "default": 3},
        "c": {"anyOf": [{"type": "string"}, {"type": "null"}], "default": None}, "d": {}}}
    assert argumentos_aceitos(esquema) == {"a": "string, required", "b": "integer, default 3",
                                          "c": "string/null, default null", "d": "any"}
    assert argumentos_aceitos(None) == {}
