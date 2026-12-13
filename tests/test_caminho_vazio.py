"""Caminho do disco vazio e recusado na fronteira MCP, em vez de virar a pasta atual do daemon.

Medido em 13/12/2026: `ingest("")`, sem fonte configurada, indexou a pasta atual e respondeu com
sucesso. No servidor o daemon roda na home. Ver `caminho_vazio_mcp`.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fastmcp import Client, FastMCP

from delegation_core.caminho_vazio_mcp import CaminhoVazioMiddleware, e_caminho_do_disco, vazios
from delegation_core.erro_tipado_mcp import ErroTipadoMiddleware

#: Parametros com nome de caminho que sao relativos ao vault (vazio ali e a raiz do vault) ou nem sao
#: caminho. Toda ferramenta nova com parametro assim cai no teste do fim ate entrar aqui ou em EXTERNOS.
DO_VAULT_OU_TEXTO = {
    ("search_vault", "folder"), ("write_note", "folder"), ("vault_list_notes", "folder"),
    ("vault_rename_note", "path"), ("vault_note_links", "path"), ("relink_folder", "folder"),
    ("relink_folder_bg", "folder"), ("ask_vault", "folder"), ("vault_dead_refs", "folder"),
    ("search_feedback", "path"), ("status_card_save", "folder"), ("rea_import_evidence", "folder"),
    ("handoff_create", "files"),
}


@pytest.mark.parametrize("ferramenta, argumentos, esperado", [
    ("ingest_folder", {"source_path": ""}, ["source_path"]),
    ("ingest_folder_bg", {"source_path": "   "}, ["source_path"]),
    ("extract_source_maps", {"source_path": "/a", "out_dir": ""}, ["out_dir"]),
    ("graph_build", {"path": "\t"}, ["path"]),
    ("graph_hook_install", {"path": ""}, ["path"]),
    ("convert_to_markdown", {"file_path": ""}, ["file_path"]),
    ("rea_import_evidence", {"bundle_path": "", "folder": ""}, ["bundle_path"]),
])
def test_caminho_do_disco_vazio_e_apontado(ferramenta, argumentos, esperado):
    assert vazios(ferramenta, argumentos) == esperado


@pytest.mark.parametrize("ferramenta, argumentos", [
    ("ingest_folder", {"source_path": "."}),          # escrito de proposito: continua a pasta atual
    ("ingest_folder", {"source_path": "/srv/docs"}),
    ("vault_note_links", {"path": ""}),               # relativo ao vault: vazio e a raiz
    ("write_note", {"folder": "", "title": "t"}),
    ("search_vault", {"query": "q", "folder": ""}),
    ("graph_build", {"path": "/repo", "name": ""}),   # nome vazio nao e caminho
])
def test_o_resto_passa(ferramenta, argumentos):
    assert vazios(ferramenta, argumentos) == []


def _app(chamadas):
    app = FastMCP("t")

    @app.tool(name="ingest_folder")
    def ingerir(source_path: str, recursive: bool = True) -> str:
        chamadas.append(source_path)
        return json.dumps({"source": source_path, "indexed": 1})

    @app.tool(name="vault_list_notes")
    def listar(folder: str) -> str:
        chamadas.append(folder)
        return json.dumps({"folder": folder, "notes": []})

    app.add_middleware(ErroTipadoMiddleware())
    app.add_middleware(CaminhoVazioMiddleware())
    return app


def test_ponta_a_ponta_a_ferramenta_nem_roda():
    chamadas = []

    async def roda():
        async with Client(_app(chamadas)) as c:
            return [await c.call_tool(n, a, raise_on_error=False) for n, a in [
                ("ingest_folder", {"source_path": ""}),
                ("ingest_folder", {"source_path": "."}),
                ("vault_list_notes", {"folder": ""}),
            ]]
    vazio, ponto, raiz = asyncio.run(roda())
    assert vazio.is_error
    erro = json.loads(vazio.content[0].text)
    assert erro["error_type"] == "invalid_input" and "source_path" in erro["error"]
    assert chamadas == [".", ""]
    assert not ponto.is_error and not raiz.is_error


def test_server_registra_o_middleware_logo_por_dentro_do_de_sinonimos():
    fonte = (Path(__file__).resolve().parents[1] / "src" / "delegation_core" / "server.py").read_text(encoding="utf-8")
    sinonimos = fonte.index("mcp.add_middleware(_SinonimosDeArgumentoMiddleware())")
    caminho = fonte.index("mcp.add_middleware(_CaminhoVazioMiddleware())")
    assert fonte.index("mcp.add_middleware(", sinonimos + 1) == caminho


def test_todo_parametro_com_nome_de_caminho_foi_classificado():
    """Ferramenta nova com `path`, `folder`, `*_path`, `*_dir` ou `file*`: ou e caminho do disco (e a
    regra a cobre), ou entra em DO_VAULT_OU_TEXTO, com o motivo no nome da ferramenta."""
    from delegation_core import server
    ferramentas = asyncio.run(server.mcp.list_tools())
    sem_classe, sobra = [], set(DO_VAULT_OU_TEXTO)
    for f in ferramentas:
        for p in (f.parameters or {}).get("properties", {}):
            if not (p in ("path", "folder") or p.endswith(("_path", "_dir")) or p.startswith("file")):
                continue
            sobra.discard((f.name, p))
            if not e_caminho_do_disco(f.name, p) and (f.name, p) not in DO_VAULT_OU_TEXTO:
                sem_classe.append(f"{f.name}.{p}")
    assert sem_classe == [], f"classifique em caminho_vazio_mcp.EXTERNOS ou em DO_VAULT_OU_TEXTO: {sem_classe}"
    assert sobra == set(), f"ferramentas que nao existem mais em DO_VAULT_OU_TEXTO: {sorted(sobra)}"
