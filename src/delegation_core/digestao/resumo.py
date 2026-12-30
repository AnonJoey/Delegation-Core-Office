"""Transcricao bruta de sessao vira resumo curado, pelo modelo local, em map-reduce.

## Por que existe

O hook de fim de sessao guarda a transcricao bruta de toda sessao do Claude
Code em `Sessions/`. O resumo curado so existe quando o agente lembra de chamar
`export_session`. Medido em 27/09: 126 transcricoes brutas (6,2 MB), e 60
delas, 2,5 MB, sao de dias sem NENHUMA sessao curada; mais 18 sem data no nome.
Para essas sessoes o unico registro e o bruto, que e justamente o texto que
mais atrapalha a busca (longo, generico, em muitos pedacos).

O openclaw resume transcricao (`src/transcripts/summary.ts`, `compaction.ts`);
o hermes comprime trajetoria. Aqui o modelo local faz o resumo, fora de hora.

## Como

1. **Pedacos**: a transcricao e cortada em fronteira de turno (`### You`,
   `### Claude`), perto de 10 mil caracteres, para caber no contexto do modelo
   local sem partir uma mensagem no meio.
2. **Map**: cada pedaco vira uma lista curta de fatos (decisao, o que foi
   feito, problema e solucao, pendencia), no idioma da conversa.
3. **Reduce**: as listas viram um resumo com secoes fixas. Quando as listas
   juntas passam de 10 mil caracteres, o reduce e feito em grupos e depois sobre os resumos
   dos grupos: a transcricao de 274 mil caracteres que o servidor tentou
   digerir de 03 a 08/12/2026 deu 36 pedacos, e as 36 listas juntas pediam
   12,5 mil tokens a um slot de 11.008. O llama.cpp recusou o reduce seis dias
   seguidos e a transcricao nunca foi resumida.
4. **Conferencia**: nome de arquivo e comando citados no resumo tem que
   aparecer na transcricao; o que nao aparece e contado como possivel invencao
   e vai no rodape da nota, em vez de ser escondido.

## Criterio de lego

`perguntar(system, prompt) -> str` e injetado. Nao sabe o que e llama, vault ou MCP.
"""

from __future__ import annotations

import re
from collections.abc import Callable

_FM = re.compile(r"^---\n.*?\n---\n?", re.S)
_TURNO = re.compile(r"^### (?:You|Claude)\b", re.M)
_CODIGO = re.compile(r"`([^`\n]{3,80})`")

MAPA = """You read one part of a conversation between a user and an AI coding assistant.
Extract only what matters later, as short bullet points, in the same language as the conversation:
- DECISION: something decided or chosen
- DONE: something built, changed, fixed or configured (name files, commands, tools)
- PROBLEM: an error or obstacle, and its cause or fix if found
- OPEN: something left pending or unresolved
Use only facts present in the text. No preamble. If nothing matters, answer: NOTHING"""

REDUZIR = """You receive bullet points extracted from consecutive parts of one work session.
Write a concise session summary in the same language as the bullets, in markdown, with exactly these sections:
## Resumo
(2 or 3 sentences: what the session was about and how it ended)
## Decisoes
## O que foi feito
## Problemas e solucoes
## Pendencias
Keep file names, commands and numbers exactly as given. Merge duplicates. Omit empty sections' bullets but keep the heading with "Nenhum." under it. No preamble."""


def corpo(texto: str) -> str:
    return _FM.sub("", texto or "", count=1)


def _linhas_ate(texto: str, alvo: int):
    """As linhas do texto; a que passa do alvo (saida de ferramenta numa linha so) sai em partes."""
    for linha in texto.splitlines(keepends=True):
        for i in range(0, len(linha), alvo):
            yield linha[i:i + alvo]


def pedacos(texto: str, alvo: int = 10_000) -> list[str]:
    """Corta em fronteira de turno. Turno maior que o alvo sozinho vira um pedaco inteiro."""
    t = corpo(texto)
    inicios = [m.start() for m in _TURNO.finditer(t)] or [0]
    if inicios[0] != 0:
        inicios = [0] + inicios
    turnos = [t[a:b] for a, b in zip(inicios, inicios[1:] + [len(t)])]
    saida, atual = [], ""
    for tu in turnos:
        if atual and len(atual) + len(tu) > alvo:
            saida.append(atual)
            atual = ""
        atual += tu
    if atual.strip():
        saida.append(atual)
    # Transcricao de reuniao (Teams, `[mm:ss] Nome: fala`) nao tem marca de turno
    # e vinha inteira como um pedaco so. 33 KB cabem no contexto do modelo
    # local; a "Human AmplifIed" de 181 KB nao caberia. Pedaco acima de 1,5x o
    # alvo e recortado em fronteira de linha.
    final = []
    for p in saida:
        if len(p) <= alvo * 1.5:
            final.append(p)
            continue
        bloco = ""
        for linha in _linhas_ate(p, alvo):
            if bloco and len(bloco) + len(linha) > alvo:
                final.append(bloco)
                bloco = ""
            bloco += linha
        if bloco.strip() or not final:
            final.append(bloco)
        else:
            final[-1] += bloco  # a quebra que sobra da linha dividida
    return final


def citacoes_sem_lastro(resumo: str, transcricao: str) -> list[str]:
    """Trechos entre crases no resumo que nao aparecem na transcricao."""
    return sorted({c for c in _CODIGO.findall(resumo) if c not in transcricao})


def _grupos(fatos: list[str], alvo: int) -> list[list[str]]:
    """Fatos consecutivos em grupos de ate `alvo` caracteres; fato maior que o alvo fica sozinho."""
    grupos, atual = [], []
    for f in fatos:
        if atual and len("\n\n".join(atual + [f])) > alvo:
            grupos.append(atual)
            atual = []
        atual.append(f)
    if atual:
        grupos.append(atual)
    return grupos


def _reduzir(fatos: list[str], perguntar: Callable[[str, str], str], alvo: int) -> str:
    """O reduce, em etapas quando as listas juntas nao cabem num pedido do tamanho de um pedaco."""
    for _ in range(6):  # 6 etapas reduzem mais de 2 elevado a 6 grupos; o teto so evita laco sem fim
        grupos = _grupos(fatos, alvo)
        if len(grupos) == 1:
            break
        novos = []
        for g in grupos:
            r = (perguntar(REDUZIR, "\n\n".join(g)) or "").strip()
            if r:
                novos.append(r)
        if not novos:
            return ""
        fatos = novos
    return (perguntar(REDUZIR, "\n\n".join(fatos)) or "").strip()


def resumir(transcricao: str, perguntar: Callable[[str, str], str], alvo: int = 10_000,
            teto_reduce: int = 10_000, *, feitas: dict[int, str] | None = None,
            guardar: Callable[[int, str], None] | None = None,
            parar: Callable[[], bool] | None = None) -> dict:
    """`teto_reduce`: o maior pedido do reduce, em caracteres; o padrao e o tamanho dos pedacos do map,
    que o servidor ja aceita.

    Retomada, para transcricao que nao termina numa execucao so. No Mac com mlx_lm.server de 11/12/2026 a
    primeira da fila tinha 3.605 KB, uns 370 pedacos a 15 ou 20 s cada: mais de duas horas antes de gravar
    qualquer coisa, e um servidor travado ou um reinicio do daemon no meio jogava tudo fora.

    - `feitas`: respostas do map ja obtidas, por indice do pedaco; o pedaco que esta ali nao vai ao modelo.
      Quem chama garante que sao da mesma transcricao, cortada com o mesmo `alvo`.
    - `guardar(i, resposta)`: chamado a cada resposta nova do map, antes do proximo pedido.
    - `parar()`: conferido antes de cada pedaco novo, depois de pelo menos um pedaco novo nesta chamada
      (para que toda chamada ande). Verdadeiro devolve `interrompido` sem fazer o reduce. O reduce nao e
      interrompido: comecado, ele vai ate o fim, porque nada dele fica guardado.
    """
    partes = pedacos(transcricao, alvo)
    feitas = dict(feitas or {})
    novas = 0
    fatos = []
    for i, p in enumerate(partes):
        if i in feitas:
            r = feitas[i]
        else:
            if novas and parar is not None and parar():
                return {"resumo": "", "partes": len(partes), "sem_lastro": [], "vazio": False,
                        "interrompido": True, "feitas": len(feitas)}
            r = (perguntar(MAPA, p) or "").strip()
            feitas[i] = r
            novas += 1
            if guardar is not None:
                guardar(i, r)
        if r and r.upper() != "NOTHING":
            fatos.append(f"(parte {i + 1})\n{r}")
    if not fatos:
        return {"resumo": "", "partes": len(partes), "sem_lastro": [], "vazio": True}
    resumo = _reduzir(fatos, perguntar, teto_reduce)
    return {"resumo": resumo, "partes": len(partes), "sem_lastro": citacoes_sem_lastro(resumo, transcricao),
            "vazio": not resumo}
