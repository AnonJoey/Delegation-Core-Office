"""Acento como caractere em toda resposta de ferramenta, num ponto so.

O PR 282 (12/12/2026) tirou o escape `\\u00e9` de quatro ferramentas (`search_vault`,
`vault_find_similar`, `vault_find_notes`, `heartbeat`) com `ensure_ascii=False`. Ficaram 196
`json.dumps` sem ele no `server.py`, e o `write_note` da mesma noite ainda respondeu
`"path": "...ileg\\u00edvel era trocado pelo padr\\u00e3o..."`. Medido no PR 282: nos 800
primeiros caracteres das notas do servidor, o escape custa 5,3% a mais, e o agente le
`Sess\\u00e3o` onde a nota diz `Sessao` com til.

Este middleware fica por dentro do de erro tipado: a resposta de texto que e um JSON inteiro
tem cada `\\uXXXX` de caractere nao ASCII trocado pelo proprio caractere. As regras:

- so JSON inteiro: texto cru (o `read_note` devolve a nota como esta) nunca muda, porque um
  `\\u00e9` escrito numa nota e conteudo, nao escape;
- so escape de verdade: a barra que vem depois de outra barra e uma barra literal, e fica;
- so nao ASCII: aspas, barra e controle (`\\u0022`, `\\u005c`, `\\u000a`) seguem escapados;
- par de surrogate vira o caractere inteiro; surrogate sozinho fica como esta;
- o JSON lido depois tem que ser igual ao de antes; se nao for, volta o original.
"""
from __future__ import annotations

import json
import logging
import re

from fastmcp.server.middleware import Middleware

logger = logging.getLogger("acento_sem_escape_mcp")

#: Acima disto a resposta passa como esta (o maior visto no livro do gss em 7 dias: 122.591).
TETO = 2_000_000

_ESCAPE = re.compile(
    r"(?<!\\)((?:\\\\)*)\\u([dD][89abAB][0-9a-fA-F]{2})\\u([dD][c-fC-F][0-9a-fA-F]{2})"  # par de surrogate
    r"|(?<!\\)((?:\\\\)*)\\u([0-9a-fA-F]{4})")                                         # escape simples


def _troca(m: re.Match) -> str:
    if m.group(2):
        alto, baixo = int(m.group(2), 16), int(m.group(3), 16)
        return m.group(1) + chr(0x10000 + ((alto - 0xD800) << 10) + (baixo - 0xDC00))
    cp = int(m.group(5), 16)
    if cp < 0x80 or 0xD800 <= cp <= 0xDFFF:
        return m.group(0)
    return m.group(4) + chr(cp)


def desescapar(texto):
    """O mesmo JSON com o acento como caractere; qualquer outra coisa volta como veio."""
    if not isinstance(texto, str) or "\\u" not in texto or len(texto) > TETO:
        return texto
    inicio = texto.lstrip()[:1]
    if inicio not in ("{", "["):
        return texto
    try:
        antes = json.loads(texto)
    except ValueError:
        return texto
    novo = _ESCAPE.sub(_troca, texto)
    if novo == texto:
        return texto
    try:
        if json.loads(novo) != antes:
            logger.warning("acento_sem_escape_mcp: o JSON mudaria; resposta mantida")
            return texto
    except ValueError:
        return texto
    return novo


class AcentoSemEscapeMiddleware(Middleware):
    async def on_call_tool(self, context, call_next):
        resultado = await call_next(context)
        try:
            for c in getattr(resultado, "content", None) or []:
                texto = getattr(c, "text", None)
                novo = desescapar(texto)
                if novo is texto:
                    continue
                c.text = novo
                estruturado = getattr(resultado, "structured_content", None)
                if isinstance(estruturado, dict) and estruturado.get("result") == texto:
                    estruturado["result"] = novo
        except Exception as e:  # noqa: BLE001 (e um extra: nunca derruba a chamada)
            logger.debug("acento_sem_escape_mcp: %s", e)
        return resultado
