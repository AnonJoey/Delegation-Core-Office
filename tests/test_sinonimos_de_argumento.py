"""Nome de argumento trocado numa ferramenta de nota vira o nome certo, antes da validacao.

Nos transcritos do PC (12/12/2026), 17 chamadas recusadas pelo nome de um argumento; 8 eram
`read_note(path=...)`. Os casos abaixo sao os medidos.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

from delegation_core.erro_tipado_mcp import ErroTipadoMiddleware
from delegation_core.sinonimos_de_argumento_mcp import SinonimosDeArgumentoMiddleware, trocar

READ = {"note_name", "section", "outline"}
UPDATE = {"note_name", "append_content", "expected_hash"}
CORRECT = {"note", "old_text", "new_text", "reason"}


@pytest.mark.parametrize("params, args, esperado", [
    (READ, {"path": "Fixes/x.md"}, {"note_name": "Fixes/x.md"}),
    (READ, {"title": "x"}, {"note_name": "x"}),
    (UPDATE, {"path": "Decisions/d.md", "content": "a"}, {"note_name": "Decisions/d.md", "append_content": "a"}),
    (UPDATE, {"note_name": "d", "content": "a"}, {"note_name": "d", "append_content": "a"}),
    (UPDATE, {"title": "d", "append": "a"}, {"note_name": "d", "append_content": "a"}),
    (CORRECT, {"note_name": "n", "old_text": "a", "new_text": "b"}, {"note": "n", "old_text": "a", "new_text": "b"}),
])
def test_os_casos_medidos_viram_o_nome_certo(params, args, esperado):
    assert trocar(args, params) == esperado


@pytest.mark.parametrize("params, args", [
    (READ, {"note_name": "a", "path": "b"}),          # o canonico veio: o sinonimo fica e a validacao decide
    (READ, {"path": "a", "title": "b"}),              # dois sinonimos: nao escolhe
    (READ, {"query": "a"}),                           # nao e sinonimo
    ({"query", "path"}, {"path": "a"}),               # sem o canonico na ferramenta
    ({"note_name", "path"}, {"path": "a"}),           # o sinonimo e parametro da propria ferramenta
])
def test_o_que_nao_pode_trocar_volta_o_mesmo_objeto(params, args):
    assert trocar(args, params) is args


def _app():
    app = FastMCP("t")

    @app.tool(name="read_note")
    def ler(note_name: str, section: str = "") -> str:
        return json.dumps({"lido": note_name, "section": section})

    @app.tool(name="vault_update_note")
    def anotar(note_name: str, append_content: str) -> str:
        return json.dumps({"nota": note_name, "texto": append_content})

    @app.tool(name="vault_correct_note")
    def corrigir(note: str, old_text: str, new_text: str) -> str:
        return json.dumps({"nota": note})

    @app.tool(name="search_vault")
    def buscar(query: str, path: str = "") -> str:
        return json.dumps({"query": query, "path": path})

    @app.tool(name="process_update")
    def progresso(process_id: str, note: str = "") -> str:
        return json.dumps({"processo": process_id, "nota": note})

    app.add_middleware(ErroTipadoMiddleware())
    app.add_middleware(SinonimosDeArgumentoMiddleware())
    return app


def test_ponta_a_ponta_pelo_cliente():
    async def roda():
        async with Client(_app()) as c:
            return [json.loads((await c.call_tool(n, a, raise_on_error=False)).content[0].text) for n, a in [
                ("read_note", {"path": "Fixes/x.md", "section": "A"}),
                ("vault_update_note", {"path": "Decisions/d.md", "content": "acrescimo"}),
                ("vault_correct_note", {"note_name": "n", "old_text": "a", "new_text": "b"}),
                ("search_vault", {"query": "q", "path": "Fixes"}),
            ]]
    ler, anotar, corrigir, buscar = asyncio.run(roda())
    assert ler == {"lido": "Fixes/x.md", "section": "A"}
    assert anotar == {"nota": "Decisions/d.md", "texto": "acrescimo"}
    assert corrigir == {"nota": "n"}
    assert buscar == {"query": "q", "path": "Fixes"}


def test_dois_sinonimos_seguem_para_a_validacao_e_dao_o_mesmo_erro_de_antes():
    async def roda():
        async with Client(_app()) as c:
            return await c.call_tool("read_note", {"path": "a", "title": "b"}, raise_on_error=False)
    r = asyncio.run(roda())
    assert r.is_error and "note_name" in r.content[0].text


def test_fora_das_ferramentas_de_nota_nada_e_trocado():
    """Em process_update o `note` e o texto do progresso: `name` ali nao e o nome de uma nota.
    A primeira versao (12/12/2026) trocava `name` por `note` em qualquer ferramenta com `note`, e
    a chamada, que era recusada, gravava o nome como nota do processo."""
    async def roda():
        async with Client(_app()) as c:
            return await c.call_tool("process_update", {"process_id": "p1", "name": "x"}, raise_on_error=False)
    r = asyncio.run(roda())
    assert r.is_error and "name" in r.content[0].text


def test_so_read_note_e_vault_sao_ferramentas_de_nota():
    from delegation_core import server
    from delegation_core.sinonimos_de_argumento_mcp import SINONIMOS, e_ferramenta_de_nota

    async def com_canonico():
        return {t.name for t in await server.mcp.list_tools()
                if set(SINONIMOS) & set((t.parameters or {}).get("properties", {}))}
    nomes = asyncio.run(com_canonico())
    # medido em 12/12: nestas quatro o `note` e texto livre, e elas ficam de fora
    livres = {"process_update", "process_update_full", "local_task_submit", "search_feedback"}
    assert livres <= nomes
    assert {n for n in nomes if e_ferramenta_de_nota(n)} == nomes - livres


def test_as_ferramentas_reais_tem_os_nomes_canonicos():
    """Se uma delas renomear o parametro, o sinonimo deixa de valer calado: este teste cai antes."""
    from delegation_core import server

    async def params(nome):
        return set((await server.mcp.get_tool(nome)).parameters["properties"])
    assert {"note_name"} <= asyncio.run(params("read_note"))
    assert {"note_name", "append_content"} <= asyncio.run(params("vault_update_note"))
    assert {"note"} <= asyncio.run(params("vault_correct_note"))
    for nome in ("read_note", "vault_update_note", "vault_correct_note"):
        assert not ({"path", "title", "content", "append"} & asyncio.run(params(nome))), nome


def test_server_registra_o_middleware_antes_do_escopo_e_da_politica():
    fonte = (Path(__file__).resolve().parents[1] / "src" / "delegation_core" / "server.py").read_text(encoding="utf-8")
    sinonimos = fonte.index("mcp.add_middleware(_SinonimosDeArgumentoMiddleware())")
    assert fonte.index("mcp.add_middleware(_AcentoSemEscapeMiddleware())") < sinonimos
    assert sinonimos < fonte.index("mcp.add_middleware(_escopos.EscopoMiddleware())")
