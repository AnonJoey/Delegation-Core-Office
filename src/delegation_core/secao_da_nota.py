"""Uma seção de uma nota pelo título, para o read_note não devolver a nota inteira.

No livro de chamadas do servidor gss (7 dias até 12/12/2026), o read_note devolveu em média
7.570 caracteres por chamada, com máximo de 39.395, sempre a nota inteira. Quem já sabe que
precisa de uma parte ("## Decisões", "## Fontes") pagava o resto.

Regras:
- título é a linha que começa com 1 a 6 `#` seguidos de espaço, fora de bloco de código;
- a seção vai do título até o próximo título de nível igual ou maior (menos `#`);
- o pedido casa sem caixa e sem acento: igual vence parte; parte de um título só vence;
  parte de vários volta com os candidatos, nunca o primeiro deles.
"""
from __future__ import annotations

import re
import unicodedata

_TITULO = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t#]*$")
_CERCA = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")


def _normal(s: str) -> str:
    s = unicodedata.normalize("NFD", s.casefold())
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).split())


def titulos(texto: str) -> list[tuple[int, int, str]]:
    """(número da linha, nível, título) de cada título fora de bloco de código."""
    achados, cerca = [], None
    for i, linha in enumerate(texto.splitlines()):
        m = _CERCA.match(linha)
        if m:
            marca = m.group(1)[0]
            if cerca is None:
                cerca = marca
            elif cerca == marca:
                cerca = None
            continue
        if cerca is None:
            t = _TITULO.match(linha)
            if t:
                achados.append((i, len(t.group(1)), t.group(2).strip()))
    return achados


def secao(texto: str, pedido: str) -> tuple[str | None, dict | None]:
    """(texto da seção, None) ou (None, motivo) com `titulos` ou `candidatos`."""
    todos = titulos(texto)
    alvo = _normal(pedido.lstrip("#"))
    iguais = [t for t in todos if _normal(t[2]) == alvo]
    partes = [t for t in todos if alvo and alvo in _normal(t[2])]
    escolhidos = iguais or partes
    if not escolhidos:
        return None, {"motivo": "no heading matches", "titulos": [t[2] for t in todos][:60]}
    if len(escolhidos) > 1:
        return None, {"motivo": "several headings match",
                      "candidatos": [("#" * t[1]) + " " + t[2] for t in escolhidos][:20]}
    linha, nivel, _ = escolhidos[0]
    return _recorte(texto.splitlines(), todos, linha, nivel), None


def _recorte(linhas: list[str], todos: list, linha: int, nivel: int) -> str:
    """Do título na `linha` até o próximo título de nível igual ou maior."""
    fim = next((t[0] for t in todos if t[0] > linha and t[1] <= nivel), None)
    return "\n".join(linhas[linha:fim]).rstrip() + "\n"


def sumario(texto: str) -> dict:
    """Os títulos com o tamanho de cada seção, para escolher a `section` sem ler a nota.

    `chars` de um título é o tamanho exato do que `secao` devolve para ele (com os subtítulos);
    `before_first_heading` é o que vem antes do primeiro título (frontmatter e abertura).
    """
    todos = titulos(texto)
    linhas = texto.splitlines()
    antes = len("\n".join(linhas[:todos[0][0]])) if todos else len(texto)
    return {"chars": len(texto), "before_first_heading": antes,
            "headings": [{"level": n, "heading": h, "chars": len(_recorte(linhas, todos, i, n))}
                         for i, n, h in todos][:200]}
