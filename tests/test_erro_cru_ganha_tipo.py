"""Erro devolvido cru por um modulo ganha error_type na fronteira MCP.

09/12/2026, daemon do gss: graph_report e vault_note_links com nome inexistente
responderam {"error": ...} sem error_type nem retryable. 101 `return {"error": ...}`
em 23 modulos chegam assim; o livro-caixa tambem os contava como sucesso.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastmcp import Client, FastMCP

from delegation_core import livro_mcp
from delegation_core.erro_tipado_mcp import ErroTipadoMiddleware, categoria, tipar


@pytest.mark.parametrize("mensagem, esperado", [
    ("No report found for graph 'x'. Call graph_build first.", "not_found"),
    ("Not a note: Fixes/x.md", "not_found"),
    ("Version 3 of Fixes/x.md not found", "not_found"),
    ("note history is disabled (historico_enabled=false)", "disabled"),
    ("passagem desligada (passagem_enabled=false)", "disabled"),
    ("Path outside the vault: ../x", "invalid_input"),
    ("title is required", "invalid_input"),
    ("A note named x.md already exists", "invalid_input"),
    ("Write failed: disco cheio", "failure"),
    ("already claimed by outro", "failure"),
])
def test_categoria_pelo_texto(mensagem, esperado):
    assert categoria(mensagem).value == esperado


def test_tipar_acrescenta_e_preserva_o_resto():
    d = json.loads(tipar(json.dumps({"error": "Version 9 of a.md not found", "versions": 3})))
    assert d == {"error": "Version 9 of a.md not found", "error_type": "not_found", "retryable": False, "versions": 3}


@pytest.mark.parametrize("texto", [
    json.dumps({"ok": True}),
    json.dumps({"error": "x", "error_type": "failure", "retryable": False}),
    json.dumps({"error": None}),
    json.dumps({"error": ""}),
    json.dumps({"error": {"code": 1}}),
    json.dumps([{"error": "x"}]),
    "error: texto solto",
    "{nao e json",
    json.dumps({"error": "x", "pad": "a" * 30_000}),
    # task_status de um job que falhou: a chamada deu certo, o job e que falhou.
    json.dumps({"id": "j1", "status": "error", "error": "boom", "task": "vault_reindex"}),
    # local_task_status de uma tarefa que deu erro.
    json.dumps({"id": "t1", "status": "error", "error": "the model returned an empty answer", "result": None}),
])
def test_tipar_nao_mexe_no_que_nao_e_envelope_sem_tipo(texto):
    assert tipar(texto) is None


def _app(*middlewares):
    app = FastMCP("t")

    @app.tool()
    def nota(path: str) -> str:
        return json.dumps({"error": f"Not a note: {path}"})

    @app.tool()
    def certo() -> str:
        return json.dumps({"error_count": 0, "notes": []})

    for m in middlewares:
        app.add_middleware(m)
    return app


def test_ponta_a_ponta_pelo_cliente():
    async def roda():
        async with Client(_app(ErroTipadoMiddleware())) as c:
            r = await c.call_tool("nota", {"path": "Fixes/x.md"})
            texto, dado = json.loads(r.content[0].text), json.loads(r.data)
            ok = await c.call_tool("certo", {})
            return texto, dado, ok.content[0].text
    texto, dado, ok = asyncio.run(roda())
    assert texto["error_type"] == "not_found" and dado["error_type"] == "not_found"
    assert texto["error"] == "Not a note: Fixes/x.md"
    assert ok == json.dumps({"error_count": 0, "notes": []})


def test_livro_conta_o_erro_cru_quando_o_middleware_fica_por_dentro(tmp_path):
    cfg = SimpleNamespace(vault=tmp_path, livro_enabled=True, livro_path=str(tmp_path / "l.sqlite3"))
    livro_mcp._LIVROS.clear()
    try:
        async def roda():
            async with Client(_app(livro_mcp.LivroMiddleware(cfg), ErroTipadoMiddleware())) as c:
                await c.call_tool("nota", {"path": "x"})
        asyncio.run(roda())
        r = {f["ferramenta"]: f for f in livro_mcp.livro(cfg).relatorio()["ferramentas"]}
        assert r["nota"]["erros"] == 1
    finally:
        livro_mcp._LIVROS.clear()


def test_server_registra_o_middleware_logo_por_dentro_do_livro():
    fonte = (Path(__file__).resolve().parents[1] / "src" / "delegation_core" / "server.py").read_text(encoding="utf-8")
    livro = fonte.index("mcp.add_middleware(livro_mcp.LivroMiddleware(cfg))")
    tipado = fonte.index("mcp.add_middleware(_ErroTipadoMiddleware())")
    seguinte = fonte.index("mcp.add_middleware(", livro + 1)
    assert livro < tipado and seguinte == tipado
