"""Chave nova que entra ligada no `update`, sem o usuario ter escrito nada.

## Por que existe

Um recurso novo do delegation-core costuma nascer com a chave `*_enabled` em
`true`. Quem atualiza ganha o recurso ligado sem ver: uma rotina noturna nova,
uma ferramenta a mais no `tools/list` de toda sessao. Numa instalacao que
desligou de proposito o modelo local e as rotinas (23/12/2026), a unica
protecao era uma conferencia a mao depois de cada update, que depende de alguem
lembrar.

## O que faz

O `update-finish`, que roda no codigo recem instalado, compara as chaves
`*_enabled` que esta versao liga por padrao com as que estavam ligadas por
padrao no update anterior (guardadas em `chaves_ligadas_por_padrao.json`) e
devolve as novas que o `config.json` nao escreve. Sem registro anterior (o
primeiro update com este modulo), devolve todas as ligadas por padrao que o
config nao escreve: nao ha como saber quais sao novas, e mostrar a mais e
melhor que esconder. O `update` imprime a lista com a linha para desligar cada
uma. Nada no config e mudado: decidir e de quem usa.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

from .arquivos_json import gravar_json, ler_json

REGISTRO = "chaves_ligadas_por_padrao.json"


def ligadas_por_padrao() -> set[str]:
    """As chaves `*_enabled` cujo padrao, no codigo carregado agora, e `true`."""
    from .config import Config
    saida = set()
    for campo in dataclasses.fields(Config):
        if campo.name.endswith("_enabled") and campo.default is True:
            saida.add(campo.name)
    return saida


def _caminhos() -> tuple[Path, Path]:
    # Lido do modulo na hora: uma copia feita no import congelaria a casa do usuario (ver config.CONFIG_FILE).
    from . import config
    return config.CONFIG_FILE, config.CONFIG_DIR / REGISTRO


def conferir(gravar: bool = True) -> dict:
    """{"step", "ok", "new_default_on", "first_check"}; grava o registro para o proximo update."""
    cfg_path, registro = _caminhos()
    agora = ligadas_por_padrao()
    escritas = set(ler_json(cfg_path, dict))
    anterior = ler_json(registro, dict).get("ligadas")
    primeira = not isinstance(anterior, list)
    base = set() if primeira else set(anterior)
    novas = sorted((agora - base) - escritas)
    if gravar:
        try:
            # Uniao com o anterior: depois de um --rollback para uma versao com menos chaves, o update
            # seguinte nao avisa de novo as que ja tinham sido mostradas.
            gravar_json(registro, {"ligadas": sorted(agora | base)})
        except OSError:
            pass
    return {"step": "new_default_on", "ok": True, "new_default_on": novas, "first_check": primeira}


def linhas_de_aviso(passo: dict) -> list[str]:
    """O texto que o `update` imprime; lista vazia quando nao ha chave nova."""
    novas = passo.get("new_default_on") or []
    if not novas:
        return []
    if passo.get("first_check"):
        cabeca = (f"{len(novas)} feature key(s) are on by default and not set in your config.json "
                  "(first check on this install, so they are not necessarily new):")
    else:
        cabeca = f"{len(novas)} feature key(s) arrived with this update already on, and your config.json does not set them:"
    linhas = [cabeca]
    linhas += [f"  - {k}" for k in novas]
    linhas.append("To keep one off, write it as false in config.json and restart the daemon:")
    linhas += [f'  "{k}": false' for k in novas]
    linhas.append("See docs/reference/feature-flags.md.")
    return linhas
