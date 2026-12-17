"""O trecho de um documento longo que o reordenador deve ler para uma pergunta.

O cross-encoder le poucos caracteres por documento (1.000 no Mac, 2.000 na GPU), e lia sempre os primeiros.
Numa transcricao isso e o cabecalho e a primeira mensagem: a parte que casou com a pergunta ficava de fora, e o
documento certo descia. Medido em 16/12/2026 numa copia do vault do gss, perfil do Mac, frase tirada do meio de 60
transcricoes: entre os 3 primeiros em 43 sem reordenar, em 21 reordenando pelo comeco.
"""

from __future__ import annotations

import unicodedata

from .lexico import termos_da_consulta

#: O comeco diz do que o documento trata; o resto do que o reordenador le e a janela com o que casou.
INICIO = 350
JANELA_MAX = 600


def _dobrar(texto: str) -> str:
    """Minusculas sem acento, com o mesmo comprimento do original: as posicoes valem nos dois."""
    saida = []
    for c in texto:
        base = unicodedata.normalize("NFD", c)[0].lower() if ord(c) > 127 else c.lower()
        saida.append(base if len(base) == 1 else c)
    return "".join(saida)


def trecho_para_ler(consulta: str, corpo: str, cabe: int) -> str:
    """O comeco de `corpo` mais a janela com mais termos distintos da consulta (a primeira, no empate),
    centrada neles.

    `cabe` e quantos caracteres o reordenador le: documento que cabe volta inteiro, e o trecho nunca passa disso,
    senao o corte do reordenador comeria a janela. Sem termo nenhum no texto, volta so o comeco.
    """
    # Texto vindo de um Mac pode ter o acento separado da letra (NFD): o termo da pergunta nao casaria.
    corpo = unicodedata.normalize("NFC", corpo)
    if len(corpo) <= cabe:
        return corpo
    inicio = min(INICIO, cabe * 35 // 100)
    janela = min(JANELA_MAX, cabe - inicio - 1)
    termos = [_dobrar(t) for t in termos_da_consulta(consulta)]
    dobrado = _dobrar(corpo)
    melhor, onde = 0, inicio
    for i in range(inicio, len(corpo), max(1, janela // 2)):
        pedaco = dobrado[i:i + janela]
        n = sum(1 for t in termos if t in pedaco)
        if n > melhor:
            melhor, onde = n, i
    # Centra nos termos achados: a janela vem de um passo fixo e podia acabar logo depois do termo, sem o contexto.
    achados = [(p, p + len(t)) for t in termos if (p := dobrado.find(t, onde, onde + janela)) >= 0]
    if achados:
        meio = (min(a for a, _ in achados) + max(z for _, z in achados)) // 2
        onde = max(inicio, min(meio - janela // 2, len(corpo) - janela))
    if onde == inicio:
        return corpo[:cabe]
    return f"{corpo[:inicio]}\n{corpo[onde:onde + janela]}"
