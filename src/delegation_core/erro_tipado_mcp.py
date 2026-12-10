"""Erro sem tipo ganha `error_type` na fronteira MCP.

As ferramentas do `server.py` montam o erro pelo pacote `erros` (o catalogo em
`docs/erros-visiveis.csv` confere). Ate 09/12/2026 havia 103 `return {"error": ...}`
em 23 modulos que nao passavam por ele, e o que deles chegava a uma ferramenta
chegava sem `error_type` nem `retryable` (visto no daemon do gss: `graph_report`
e `vault_note_links` com nome inexistente). Os modulos agora tipam na origem e
o catalogo os le; este middleware fica para o que ainda escapar (uma mensagem
repassada de fora do pacote, um modulo novo antes do teste o pegar). O livro-caixa (`livro_mcp`) tambem so
conta como erro a resposta com `error_type`, entao essas chamadas entravam como
sucesso.

Este middleware fica por dentro do livro-caixa: le a resposta de texto da
ferramenta e, quando ela e um objeto com `error` de texto, sem `error_type` e
sem `status` (que marca o relato de um job, ver `tipar`), acrescenta os dois campos pelo texto da mensagem. So tres categorias saem do
texto, as que mudam o que o agente faz: `not_found`, `disabled` e
`invalid_input`. O resto (conflito de estado, excecao repassada, "so dentro do
daemon") fica `failure`, que e o que se sabe. A mensagem e os outros campos
seguem iguais.

O conserto de cada modulo continua valendo: o tipo dito na origem nao depende
de ler o texto.

Argumento errado tambem passa por aqui. A validacao do fastmcp roda antes da
ferramenta e levanta uma excecao, que chegava ao cliente como o texto cru do
pydantic: dizia qual argumento sobrou ou faltou, mas nao quais a ferramenta
aceita, e repetia o dicionario inteiro de argumentos (`input_value`), com o
texto que fosse. No livro-caixa do gss, nos 7 dias ate 09/12/2026, 11 chamadas
terminaram assim (`ValidationError`), em cinco ferramentas: `vault_note_hash` e
`vault_update_note` (3 cada), `read_note` e `search_vault` (2 cada) e
`write_note` (1). Agora a resposta e
`invalid_input`, com cada problema pelo nome do argumento e a lista do que a
ferramenta aceita (`accepted_arguments`), sem repetir os valores. A chamada
continua marcada como erro (`isError`), como era.
"""
from __future__ import annotations

import json
import logging
import re

from fastmcp.exceptions import ValidationError as _ValidacaoDoFastmcp
from fastmcp.server.middleware import Middleware
from fastmcp.tools import ToolResult
from mcp.types import TextContent
from pydantic import ValidationError as _ValidacaoDoPydantic

from . import erros

logger = logging.getLogger("erro_tipado_mcp")

#: Resposta maior que isso nao e um envelope de erro; nao vale o json.loads.
_TETO = 20_000

_DESLIGADO = re.compile(r"\bdisabled\b|\bdesligad[ao]\b", re.I)
_NAO_ACHADO = re.compile(
    r"not found|no longer exists|has not been built|^no \S+ (?:found|named)\b|"
    r"^no (?:report|graph|unique|git)\b|^not a (?:note|directory)\b|^unknown (?:server|workspace)\b", re.I)
_ENTRADA = re.compile(
    r"^invalid\b|\bmust\b|\bis required\b|^unknown (?:format|action)\b|outside the vault|"
    r"\bcannot be empty\b|\bnao pode ser vazi[oa]\b|^only \.|resolves to the same|\balready exists\b|"
    r"\breferences unknown\b", re.I)


def categoria(mensagem: str) -> erros.Categoria:
    if _DESLIGADO.search(mensagem):
        return erros.Categoria.DESLIGADO
    if _NAO_ACHADO.search(mensagem):
        return erros.Categoria.NAO_ENCONTRADO
    if _ENTRADA.search(mensagem):
        return erros.Categoria.ENTRADA_INVALIDA
    return erros.Categoria.FALHA


def tipar(texto: str) -> str | None:
    """O texto com `error_type` e `retryable`, ou None quando nao ha o que mudar."""
    if (not isinstance(texto, str) or len(texto) > _TETO or not texto.startswith("{")
            or '"error"' not in texto or '"error_type"' in texto):
        return None
    try:
        d = json.loads(texto)
    except ValueError:
        return None
    if not isinstance(d, dict) or not isinstance(d.get("error"), str) or not d["error"] or "error_type" in d:
        return None
    # Com `status`, a resposta relata o estado de outra coisa: `task_status` e
    # `local_task_status` devolvem o registro do job, e um job que falhou vem com
    # `status: "error"` e `error` preenchido numa chamada que deu certo. O
    # `daemon.next_poll_wait` ja decide por `status`, nao pela chave `error`.
    if "status" in d:
        return None
    envelope = erros.erro(categoria(d["error"]), d["error"])
    envelope.update({k: v for k, v in d.items() if k not in envelope})
    return json.dumps(envelope, ensure_ascii=False)


def argumentos_aceitos(esquema: dict | None) -> dict[str, str]:
    """{nome: "tipo, required" | "tipo, default X" | "tipo"} pelo esquema JSON dos parametros da ferramenta."""
    esquema = esquema or {}
    exigidos = set(esquema.get("required") or [])
    saida = {}
    for nome, p in (esquema.get("properties") or {}).items():
        tipos = [p["type"]] if p.get("type") else [x.get("type", "?") for x in p.get("anyOf") or []]
        tipo = "/".join(str(x) for x in tipos) or "any"
        if nome in exigidos:
            saida[nome] = f"{tipo}, required"
        elif "default" in p:
            saida[nome] = f"{tipo}, default {json.dumps(p['default'], ensure_ascii=False)}"
        else:
            saida[nome] = tipo
    return saida


def argumentos_errados(ferramenta: str, causa: _ValidacaoDoPydantic, esquema: dict | None) -> dict:
    """O envelope `invalid_input` de uma chamada com argumento errado. Os valores passados nao voltam."""
    problemas = []
    for e in causa.errors(include_url=False, include_input=False):
        onde = ".".join(str(x) for x in e.get("loc") or ()) or "?"
        problemas.append(f"{onde}: {e.get('msg', '')}")
    mensagem = f"invalid arguments for {ferramenta}: " + "; ".join(problemas)
    return erros.entrada_invalida(mensagem, accepted_arguments=argumentos_aceitos(esquema))


async def _ferramenta(context):
    try:
        return await context.fastmcp_context.fastmcp.get_tool(context.message.name)
    except Exception:  # noqa: BLE001 - sem a ferramenta, a resposta sai sem a lista dos aceitos
        return None


class ErroTipadoMiddleware(Middleware):
    async def on_call_tool(self, context, call_next):
        try:
            resultado = await call_next(context)
        except _ValidacaoDoFastmcp as e:
            if not isinstance(e.__cause__, _ValidacaoDoPydantic):
                raise
            ferramenta = await _ferramenta(context)
            envelope = argumentos_errados(context.message.name, e.__cause__, getattr(ferramenta, "parameters", None))
            # `is_error` como antes (a ferramenta nem rodou), o que tambem poupa o cliente de
            # conferir o esquema de saida, que um envelope de erro nao segue. O livro-caixa,
            # por fora, le o `error_type` do texto, como le o de qualquer erro tipado.
            return ToolResult(content=[TextContent(type="text", text=json.dumps(envelope, ensure_ascii=False))],
                              is_error=True)
        try:
            for c in getattr(resultado, "content", None) or []:
                novo = tipar(getattr(c, "text", None))
                if novo is None:
                    continue
                c.text = novo
                estruturado = getattr(resultado, "structured_content", None)
                if isinstance(estruturado, dict) and isinstance(estruturado.get("result"), str):
                    estruturado["result"] = novo
        except Exception as e:  # noqa: BLE001 (tipar e um extra: nunca derruba a chamada)
            logger.debug("erro_tipado_mcp: %s", e)
        return resultado
