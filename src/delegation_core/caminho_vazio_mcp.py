"""Caminho vazio numa ferramenta que le o disco fora do vault e recusado, em vez de virar a pasta atual.

`Path("")` e `Path(".")`: a pasta atual do processo. As ferramentas que recebem um caminho do disco
(`ingest_folder`, `graph_build`, `convert_to_markdown` e as outras de `EXTERNOS`) o resolvem direto, e
um texto vazio passava como a pasta onde o daemon roda. Medido em 13/12/2026: `ingest("")`, sem fonte
configurada, indexou a pasta atual (o arquivo dela entrou no indice, `source` igual a pasta atual) e
respondeu com sucesso. O daemon do servidor roda como servico de usuario do systemd sem
`WorkingDirectory`, e ali a pasta atual e a home: `ingest_folder(source_path="")` indexaria a home
inteira. O cliente fala com o daemon por HTTP, entao a pasta atual do daemon nunca e a do agente.

Vale so para texto vazio ou so de espaco. `"."` continua sendo a pasta atual, porque e escrito de
proposito. Os caminhos relativos a raiz do vault (`folder`, e `path` nas ferramentas `vault_*`) nao
entram: vazio ali e a raiz do vault, que e um pedido valido.
"""
from __future__ import annotations

import json
import logging

from fastmcp.server.middleware import Middleware
from fastmcp.tools import ToolResult
from mcp.types import TextContent

from . import erros

logger = logging.getLogger("delegation_core.caminho_vazio")

#: Parametros que sao caminho do disco em qualquer ferramenta.
EXTERNOS = frozenset({"source_path", "file_path", "out_dir", "bundle_path", "repo_path"})


def e_caminho_do_disco(ferramenta: str, parametro: str) -> bool:
    """`path` so e caminho do disco nas ferramentas do grafo de codigo; nas outras e de nota."""
    return parametro in EXTERNOS or (parametro == "path" and ferramenta.startswith("graph_"))


def vazios(ferramenta: str, argumentos: dict) -> list[str]:
    """Os parametros de caminho do disco que vieram como texto vazio, em ordem alfabetica."""
    return sorted(nome for nome, valor in argumentos.items()
                  if isinstance(valor, str) and not valor.strip() and e_caminho_do_disco(ferramenta, nome))


class CaminhoVazioMiddleware(Middleware):
    async def on_call_tool(self, context, call_next):
        argumentos = getattr(context.message, "arguments", None)
        nome = getattr(context.message, "name", "")
        faltam = vazios(nome, argumentos) if isinstance(argumentos, dict) else []
        if faltam:
            logger.info("caminho_vazio: %s recusou %s", nome, faltam)
            envelope = erros.entrada_invalida(
                f"empty path for {nome}: {', '.join(faltam)}. An empty path would be the current folder of "
                "the server process, not yours. Pass an absolute path.")
            return ToolResult(content=[TextContent(type="text", text=json.dumps(envelope, ensure_ascii=False))],
                              is_error=True)
        return await call_next(context)
