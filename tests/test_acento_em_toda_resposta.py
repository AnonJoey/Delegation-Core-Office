"""Toda resposta JSON de ferramenta sai com o acento como caractere, num middleware so.

Na noite de 12/12/2026 o `write_note` ainda respondia `padr\\u00e3o` depois do PR 282, que
consertou quatro ferramentas uma a uma; restavam 196 `json.dumps` sem `ensure_ascii=False`.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

from delegation_core.acento_sem_escape_mcp import AcentoSemEscapeMiddleware, desescapar
from delegation_core.erro_tipado_mcp import ErroTipadoMiddleware


@pytest.mark.parametrize("valor", [
    {"t": "ação é"},
    {"titulo": "Sessão de 11-12", "lista": ["configuração", "padrão"], "n": 3},
    {"emoji": "😀 e 🚀"},
    ["número", {"aninhado": "coração"}],
])
def test_mesmo_json_com_o_caractere(valor):
    texto = json.dumps(valor)
    novo = desescapar(texto)
    assert json.loads(novo) == valor
    assert "\\u" not in novo


@pytest.mark.parametrize("valor", [
    {"t": "\\u00e9 escrito na nota"},   # barra literal seguida de u00e9: conteudo, nao escape
    {"t": "aspas \" e quebra\nde linha\tcom tab"},
    {"t": "\x01 controle"},
])
def test_o_que_nao_e_acento_escapado_continua_igual(valor):
    texto = json.dumps(valor)
    assert json.loads(desescapar(texto)) == valor
    assert desescapar(texto) == texto


def test_barra_escapada_seguida_de_acento():
    valor = ["\\" + "é"]
    novo = desescapar(json.dumps(valor))
    assert json.loads(novo) == valor and "é" in novo


def test_surrogate_sozinho_fica_como_esta():
    texto = '{"t": "\\ud83d sozinho"}'
    assert desescapar(texto) == texto


@pytest.mark.parametrize("texto", [
    "nota crua com \\u00e9 escrito",             # read_note: texto da nota, nunca JSON
    "# Titulo\n\n{\"parece\": \"json\\u00e9\"} no meio",
    '{"quebrado": "\\u00e9"',                    # JSON incompleto
    "",
])
def test_texto_que_nao_e_json_inteiro_nao_muda(texto):
    assert desescapar(texto) == texto


def _app(*middlewares):
    app = FastMCP("t")

    @app.tool()
    def escreve() -> str:
        return json.dumps({"status": "ok", "path": "Fixes/config ilegível era trocado pelo padrão.md"})

    @app.tool()
    def crua() -> str:
        return "texto da nota com \\u00e9 literal"

    @app.tool()
    def falha() -> str:
        return json.dumps({"error": "Not a note: Seção"})

    for m in middlewares:
        app.add_middleware(m)
    return app


def test_ponta_a_ponta_pelo_cliente_com_o_de_erro_por_fora():
    async def roda():
        async with Client(_app(ErroTipadoMiddleware(), AcentoSemEscapeMiddleware())) as c:
            a = await c.call_tool("escreve", {})
            b = await c.call_tool("crua", {})
            e = await c.call_tool("falha", {})
            return a, b, e
    a, b, e = asyncio.run(roda())
    assert "padrão" in a.content[0].text and "\\u" not in a.content[0].text
    assert json.loads(a.data)["path"].endswith("padrão.md") and "\\u" not in a.data
    assert b.content[0].text == "texto da nota com \\u00e9 literal"
    erro = json.loads(e.content[0].text)
    assert erro["error_type"] == "not_found" and "Seção" in e.content[0].text


def test_server_registra_o_middleware_logo_por_dentro_do_de_erro():
    fonte = (Path(__file__).resolve().parents[1] / "src" / "delegation_core" / "server.py").read_text(encoding="utf-8")
    tipado = fonte.index("mcp.add_middleware(_ErroTipadoMiddleware())")
    acento = fonte.index("mcp.add_middleware(_AcentoSemEscapeMiddleware())")
    assert fonte.index("mcp.add_middleware(", tipado + 1) == acento
