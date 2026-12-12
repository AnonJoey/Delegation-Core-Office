"""Ler so o comeco de uma nota e separar o frontmatter dele, sem modelo e sem indice.

Varreduras que olham muitas notas (envelhecimento, autoridade, resumo de inicio de sessao) nao
precisam do corpo inteiro: o frontmatter esta no comeco. Ler 8 KiB de cada nota em vez do arquivo
inteiro e o que deixa uma varredura de milhares de notas barata. Um frontmatter que passa disso,
ou que o YAML nao entende, conta como ausente: e melhor perder uma etiqueta que quebrar a varredura.
"""

from __future__ import annotations

import re
from pathlib import Path

CABECA_BYTES = 8192
_FRONTMATTER = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)


def ler_cabeca(caminho: Path, n: int = CABECA_BYTES) -> str | None:
    try:
        with Path(caminho).open("rb") as f:
            # CRLF vira LF: nota gravada no Windows tem CR, e o frontmatter abaixo procura `\n`
            # (no Windows a fixacao, as etiquetas e o expires_at sumiam; CI de 17/11/2026).
            return f.read(n).decode("utf-8", errors="ignore").replace("\r\n", "\n")
    except OSError:
        return None


_FRONTMATTER_NO_COMECO = re.compile(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
#: Linha de frontmatter: chave YAML, item de lista, continuacao recuada ou comentario.
_LINHA_DE_FRONTMATTER = re.compile(r"^(?:[A-Za-z_][\w .-]*:|[ \t]+\S|-[ \t]|#)")


def sem_frontmatter(texto: str) -> str:
    """O texto sem o frontmatter do comeco, e sem as linhas em branco logo depois dele.

    Um frontmatter que nao fecha (o pedaco do indice cortado no meio dele) fica: sem o `---` de
    fechamento nao da para saber onde o corpo comeca. Medido em 12/12/2026 no vault do gss (81.559
    notas): o frontmatter ocupa em media 149 dos 800 primeiros caracteres, e o trecho de 60 de um
    search_vault era so `---` e `title:`.
    """
    m = _FRONTMATTER_NO_COMECO.match(texto)
    if m is None:
        return texto
    # Um pedaco do meio da nota pode comecar pelo separador `---` que o vault_update_note poe antes de
    # cada atualizacao: o bloco ate o proximo `---` e texto, nao frontmatter. Medido no indice do gss em
    # 12/12/2026: 10 de 138.462 pedacos comecavam assim, e o trecho perdia o texto entre os dois.
    if not all(_LINHA_DE_FRONTMATTER.match(linha) for linha in m.group(1).splitlines() if linha.strip()):
        return texto
    return texto[m.end():].lstrip("\r\n")


def frontmatter_de(texto: str) -> dict:
    """O frontmatter como dicionario; `{}` se nao houver, se estiver quebrado ou se nao for um mapa."""
    m = _FRONTMATTER.match(texto.replace("\r\n", "\n"))
    if m is None:
        return {}
    try:
        import yaml

        fm = yaml.safe_load(m.group(1))
    except Exception:  # noqa: BLE001 - frontmatter quebrado conta como ausente
        return {}
    return fm if isinstance(fm, dict) else {}


def dividir(texto: str) -> tuple[dict, str]:
    """(frontmatter, corpo) de uma nota inteira."""
    texto = texto.replace("\r\n", "\n")
    m = _FRONTMATTER.match(texto)
    if m is None:
        return {}, texto
    return frontmatter_de(texto), texto[m.end():]
