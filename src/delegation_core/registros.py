"""Ler os logs do proprio delegation-core, filtrados e sem segredo.

## Por que existe

Na noite de 26 para 27/09 os achados de producao sairam de log lido a mao: o
`reindex.log` com linhas duplicadas e intercaladas mostrou dois reindex
concorrentes; o log do daemon mostrou o job que nunca terminava. Um agente sem
shell nao le log nenhum, e com shell le 1 MB de `HTTP Request: POST /mcp`
para achar tres linhas. O grafana tem exploracao de log com filtro
(`public/app/features/explore/Logs`); isto e o minimo disso.

## Regras

- **So fontes conhecidas**, por nome, dentro do diretorio de config. Nunca um
  caminho vindo do chamador: ler arquivo arbitrario por uma ferramenta MCP e
  exatamente o tipo de porta que o `resolve_in_vault` existe para fechar.
- **Ruido fora por padrao**: `HTTP Request:`, `POST /mcp`, `Processing request
  of type` sao mais de 90% do `server.log` e nao dizem nada.
- **Le do fim**: o `llama_cpp.log` tem 4 MB; so o fim interessa.
- **Segredo coberto** pelo pacote `segredos` antes de sair, incluindo o
  `server_token` literal.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .procs import sem_janela
from .segredos import redigir

FONTES = {
    "server": "server.log",
    "llama": "llama_cpp.log",
    "reindex": "reindex.log",
    "alertas": "alertas.log",
    "maintenance": "maintenance.log",
    "llama_stop": "llama_stop.log",
}

RUIDO = re.compile(r"HTTP Request:|POST /mcp|GET /api/|Processing request of type|\[\d+B blob data\]|Created new transport with session ID|Terminating session:")
_NIVEL = re.compile(r"\[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\]")
_APELIDOS = {"WARN": "WARNING", "ERR": "ERROR", "FATAL": "CRITICAL", "TRACE": "DEBUG", "ALL": ""}
_ORDEM = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}


def _cauda(caminho: Path, max_bytes: int) -> list[str]:
    tam = caminho.stat().st_size
    with caminho.open("rb") as f:
        if tam > max_bytes:
            f.seek(tam - max_bytes)
            f.readline()  # descarta a linha cortada
        return f.read().decode("utf-8", errors="replace").splitlines()


_MARCA = re.compile(r"\[REDIGIDO:([a-z_]+)")


def _marcas(linha: str) -> dict[str, int]:
    """Quantos segredos cobertos a linha traz, por tipo."""
    c: dict[str, int] = {}
    for tipo in _MARCA.findall(linha):
        c[tipo] = c.get(tipo, 0) + 1
    return c


#: Prazo do filtro que roda em processo a parte.
PRAZO_DO_FILTRO_S = 5.0
_FILTRAR = ("import json,re,sys\n"
            "d=json.load(sys.stdin)\n"
            "rx=re.compile(d['filtro'],re.IGNORECASE)\n"
            "print(json.dumps([bool(rx.search(x)) for x in d['linhas']]))")


def _que_casam(filtro: str, rx, linhas: list[str]) -> list[bool] | None:
    """Quais linhas casam com o filtro; None se passou do prazo.

    Expressao com repeticao roda em outro processo: `(\\w+\\s?)+failed` contra uma linha levou mais de 60 s, e o `re`
    nao solta o GIL, entao nenhuma outra thread do daemon andava (30/12/2026).
    """
    if not any(c in filtro for c in "*+?{"):
        return [bool(rx.search(x)) for x in linhas]
    try:
        r = subprocess.run([sys.executable, "-I", "-c", _FILTRAR], input=json.dumps({"filtro": filtro, "linhas": linhas}),
                           capture_output=True, text=True, encoding="utf-8", timeout=PRAZO_DO_FILTRO_S, check=True,
                           **sem_janela())
    except subprocess.TimeoutExpired:
        return None
    return json.loads(r.stdout)


def ler(config_dir: Path, fonte: str, linhas: int = 100, filtro: str = "", nivel: str = "",
        com_ruido: bool = False, max_bytes: int = 2_000_000, segredos_extras: tuple[str, ...] = ()) -> dict:
    if fonte not in FONTES:
        return {"erro": f"fonte desconhecida: {fonte!r}", "fontes": sorted(FONTES)}
    caminho = Path(config_dir) / FONTES[fonte]
    if not caminho.is_file():
        return {"fonte": fonte, "linhas": [], "existe": False}
    try:
        rx = re.compile(filtro, re.IGNORECASE) if filtro else None
    except re.error as e:
        return {"erro": f"filtro invalido: {e}"}
    pedido = _APELIDOS.get(nivel.strip().upper(), nivel.strip().upper())
    if pedido and pedido not in _ORDEM:
        return {"erro": f"nivel desconhecido: {nivel!r}; use {', '.join(_ORDEM)}"}
    minimo = _ORDEM.get(pedido, 0)
    brutas = _cauda(caminho, max_bytes)
    saida = []
    cobertos: dict[str, int] = {}
    # O trecho inteiro e redigido de uma vez, e nao linha a linha: uma chave privada e um bearer com o
    # valor na linha de baixo ocupam varias linhas, e linha a linha nenhum padrao casava com eles.
    # Limite: se o corte da cauda cai no meio de uma chave, o que sobrou dela nao tem o cabecalho.
    aceita = False
    texto, _ = redigir("\n".join(brutas), segredos_extras)
    for ln in texto.split("\n") if brutas else ():
        # A redacao vem ANTES do filtro e do nivel. Com o filtro sobre a linha crua, a presenca
        # ou ausencia de resultado respondia se o segredo comecava por um prefixo, e um token de leitura
        # reconstruia o segredo caractere a caractere (40 caracteres em 1.701 chamadas, medido).
        c = _marcas(ln)
        if not com_ruido and RUIDO.search(ln):
            continue
        if minimo:
            m = _NIVEL.search(ln)
            if m:  # a linha sem nivel (o traceback) segue a de cima
                aceita = _ORDEM[m.group(1)] >= minimo
            if not aceita:
                continue
        saida.append((ln, c))
    if rx and saida:
        casam = _que_casam(filtro, rx, [ln for ln, _ in saida])
        if casam is None:
            return {"erro": f"filtro invalido: passou de {PRAZO_DO_FILTRO_S:g} s; use uma expressao mais simples"}
        saida = [x for x, casa in zip(saida, casam) if casa]
    saida = saida[-max(1, min(linhas, 2000)):]
    for _, c in saida:  # contados so os segredos das linhas devolvidas, como antes
        for tipo, n in c.items():
            cobertos[tipo] = cobertos.get(tipo, 0) + n
    saida = [ln for ln, _ in saida]
    texto = "\n".join(saida)
    return {"fonte": fonte, "existe": True, "linhas": texto.splitlines() if texto else [],
            "lidas_do_fim": len(brutas), "segredos_cobertos": cobertos,
            "tamanho_arquivo": os.path.getsize(caminho)}


def segredos_do_config(cfg, token: str = "") -> tuple[str, ...]:
    """Os segredos literais que a leitura dos logs cobre: o token mestre e o de cada cliente.

    O `logs` do MCP cobria so o token mestre e o painel cobria tambem os `client_tokens`; agora os dois
    usam esta lista."""
    extras = [t for t in (token or getattr(cfg, "server_token", "") or "",) if t]
    for info in (getattr(cfg, "client_tokens", None) or {}).values():
        tok = info.get("token") if isinstance(info, dict) else (info if isinstance(info, str) else "")
        if tok:
            extras.append(tok)
    return tuple(extras)
