"""O aviso de quais paginas de um PDF nao tem texto a ler. O `extractor` e o `markitdown` usam."""

from __future__ import annotations


INICIO_DO_AVISO = "[Pages with no text to read"


def aviso_de_paginas_sem_texto(numeros: list[int]) -> str:
    """A linha que diz quais paginas nao tem texto a ler, ou "" se todas tem."""
    if not numeros:
        return ""
    faixas, inicio = [], numeros[0]
    for n, seguinte in zip(numeros, [*numeros[1:], None]):
        if seguinte != n + 1:
            faixas.append(str(n) if n == inicio else f"{inicio}-{n}")
            inicio = seguinte
    return f"\n\n{INICIO_DO_AVISO} (scanned or blank): {', '.join(faixas)}]"
