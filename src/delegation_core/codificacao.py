"""Em que codificacao estao os bytes de um texto do usuario. Sem dependencia: o historico e as notas usam."""

from __future__ import annotations

import re


def decodificar(dados: bytes) -> str:
    """UTF-8 (com ou sem BOM), ou cp1252 quando o arquivo esta em cp1252.

    Um arquivo quase todo UTF-8 com um pedaco estragado segue UTF-8: so vai para cp1252 quem tem mais sequencias
    de bytes invalidos do que caracteres acentuados validos. O caractere de troca que ja estava escrito no arquivo
    e texto valido, e nao conta.
    """
    texto = dados.decode("utf-8-sig", errors="surrogateescape")
    invalidas = len(re.findall("[\udc80-\udcff]+", texto))
    if not invalidas:
        return texto
    validos = sum(1 for c in texto if ord(c) > 127 and not 0xDC80 <= ord(c) <= 0xDCFF)
    return dados.decode("cp1252" if invalidas > validos else "utf-8-sig", errors="replace")
