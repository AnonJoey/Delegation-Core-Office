"""Em que codificacao estao os bytes de um texto do usuario. Sem dependencia: o historico e as notas usam."""

from __future__ import annotations

import hashlib
import re


def hash_texto(dados: bytes | str) -> str:
    """O hash de uma nota, o do `expected_hash` das ferramentas e do painel."""
    if isinstance(dados, str):
        dados = dados.encode("utf-8")
    return hashlib.sha256(dados).hexdigest()[:16]


def decodificar(dados: bytes) -> str:
    """UTF-8 (com ou sem BOM), ou cp1252 quando o arquivo esta em cp1252.

    Um arquivo quase todo UTF-8 com um pedaco estragado segue UTF-8: so vai para cp1252 quem tem mais sequencias
    de bytes invalidos do que caracteres acentuados validos. O caractere de troca que ja estava escrito no arquivo
    e texto valido, e nao conta.
    """
    if dados[:2] in (b"\xff\xfe", b"\xfe\xff"):  # o "Unicode" do Bloco de Notas
        return dados.decode("utf-16", errors="replace")
    texto = dados.decode("utf-8-sig", errors="surrogateescape")
    invalidas = len(re.findall("[\udc80-\udcff]+", texto))
    if not invalidas:
        return texto
    validos = sum(1 for c in texto if ord(c) > 127 and not 0xDC80 <= ord(c) <= 0xDCFF)
    return dados.decode("cp1252" if invalidas > validos else "utf-8-sig", errors="replace")


def decodificar_para_gravar(dados: bytes) -> str:
    """`decodificar` de um texto que vai ser gravado de volta, com `\\n`. Levanta ValueError se ele sairia trocado.

    Mais rigido que a leitura: o arquivo com UTF-8 e cp1252 misturados se le com um pedaco estragado, e gravado assim o
    estrago fica (30/12/2026).
    """
    try:
        texto = dados.decode("utf-16" if dados[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        solto = dados.decode("utf-8-sig", errors="surrogateescape")
        misturado = any(ord(c) > 127 and not 0xDC80 <= ord(c) <= 0xDCFF for c in solto)
        texto = decodificar(dados)
        if misturado or "\ufffd" in texto:
            texto = "\0"
    # UTF-16 tem um NUL por letra, no arquivo todo ou no pedaco que o `>>` do PowerShell pos no fim; um solto e so um
    # caractere.
    if texto.count("\0") * 4 > len(texto) or re.search(r"(?:[^\0]\0){3}", texto):
        raise ValueError("the note is not in UTF-8, UTF-16 or Windows-1252, or mixes them; writing it back would "
                         "change its text. Convert it to UTF-8 first.")
    return texto.replace("\r\n", "\n").replace("\r", "\n")
