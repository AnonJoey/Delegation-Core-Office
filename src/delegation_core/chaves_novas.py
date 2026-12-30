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
padrao no ultimo update que mostrou o aviso (guardadas em
`chaves_ligadas_por_padrao.json`) e devolve as novas que o `config.json` nao
escreve. O registro so e gravado quando o pai diz que mostra o aviso
(`installer.PAI_MOSTRA_O_AVISO`); sem isso a lista e devolvida e fica para o
update seguinte. Sem registro anterior (o
primeiro update com este modulo), devolve todas as ligadas por padrao que o
config nao escreve: nao ha como saber quais sao novas, e mostrar a mais e
melhor que esconder. O `update` imprime a lista com a linha para desligar cada
uma. Nada no config e mudado: decidir e de quem usa.

## Rotinas da agenda (28/12/2026)

Rotina nova da agenda nao tem chave `*_enabled`: entra em `vigia.TAREFAS_PADRAO`
e roda em toda instalacao cujo config nao escreve `agenda_tarefas`. A
`digestao-continua` (de hora em hora, com o modelo local) e a
`baixar-notas-da-nuvem` chegaram assim numa instalacao que atualizou da 0.16.1
para a 0.18.0, sem aviso. O mesmo registro guarda agora os nomes das rotinas
padrao, e o `update` lista as novas, com o cron e a acao de cada uma. Config que
escreve `agenda_tarefas` nao recebe aviso de rotina: a lista dele substitui a
padrao, entao a rotina nova nao roda ali.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

from .arquivos_json import gravar_json, ler_json

REGISTRO = "chaves_ligadas_por_padrao.json"

#: Chaves ligadas por padrao que mudam custo ou memoria e nao terminam em `_enabled`. A
#: `busca_reordenar` passou a valer no Mac entre a v0.17.0 e a v0.18.0 (na CPU), numa instalacao
#: que tinha decidido ficar sem o reordenador, e o aviso nao a citava (relato de 29/12/2026).
OUTRAS_CHAVES = ("busca_reordenar",)


def ligadas_por_padrao() -> set[str]:
    """As chaves `*_enabled`, e as de `OUTRAS_CHAVES`, cujo padrao no codigo carregado agora e `true`."""
    from .config import Config
    saida = set()
    for campo in dataclasses.fields(Config):
        if (campo.name.endswith("_enabled") or campo.name in OUTRAS_CHAVES) and campo.default is True:
            saida.add(campo.name)
    return saida


def rotinas_padrao() -> dict[str, dict]:
    """As rotinas que a agenda roda quando o config nao escreve `agenda_tarefas`, pelo nome."""
    from .vigia import TAREFAS_PADRAO
    return {t["nome"]: t for t in TAREFAS_PADRAO}


def _caminhos() -> tuple[Path, Path]:
    # Lido do modulo na hora: uma copia feita no import congelaria a casa do usuario (ver config.CONFIG_FILE).
    from . import config
    return config.CONFIG_FILE, config.CONFIG_DIR / REGISTRO


def _so_texto(itens: list) -> set[str]:
    """Os itens que sao texto. Um numero ou um objeto no registro (editado a mao, corrompido)
    levantava TypeError na comparacao e o passo falhava em todo update dali em diante."""
    return {i for i in itens if isinstance(i, str)}


def conferir(gravar: bool = True) -> dict:
    """{"step", "ok", "new_default_on", "first_check", "new_default_routines", "routines_first_check"}.

    `gravar` e "quem chamou vai mostrar o aviso": so entao o registro e gravado para o
    proximo update, com `mostrado`. Registro sem `mostrado` foi gravado por uma versao
    que o gravava sem saber se o aviso ia aparecer (pai da 0.16.1 ou da 0.17.0, que nao
    imprime): conta como primeira conferencia.
    """
    cfg_path, registro = _caminhos()
    agora = ligadas_por_padrao()
    config_escrito = ler_json(cfg_path, dict)
    escritas = set(config_escrito)
    gravado = ler_json(registro, dict)
    mostrado = gravado.get("mostrado") is True
    anterior = gravado.get("ligadas")
    primeira = not (mostrado and isinstance(anterior, list))
    base = set() if primeira else _so_texto(anterior)
    novas = sorted((agora - base) - escritas)

    rotinas = rotinas_padrao()
    rotinas_antes = gravado.get("rotinas")
    rotinas_primeira = not (mostrado and isinstance(rotinas_antes, list))
    base_rotinas = set() if rotinas_primeira else _so_texto(rotinas_antes)
    # Com agenda_tarefas escrita (mesmo vazia), a lista padrao nao roda: nao ha rotina nova a avisar.
    usa_padrao = config_escrito.get("agenda_tarefas") is None
    rotinas_novas = [rotinas[n] for n in sorted(set(rotinas) - base_rotinas)] if usa_padrao else []
    if gravar:
        try:
            # Uniao com o anterior: depois de um --rollback para uma versao com menos chaves, o update
            # seguinte nao avisa de novo as que ja tinham sido mostradas.
            gravar_json(registro, {"ligadas": sorted(agora | base),
                                   "rotinas": sorted(set(rotinas) | base_rotinas),
                                   "mostrado": True})
        except OSError:
            pass
    passo = {"step": "new_default_on", "ok": True, "new_default_on": novas, "first_check": primeira,
             "new_default_routines": rotinas_novas, "routines_first_check": rotinas_primeira}
    if rotinas_novas and config_escrito.get("agenda_enabled") is False:
        # Laco da agenda desligado: a rotina nova esta na lista padrao e nao roda.
        passo["scheduler_off"] = True
    return passo


def linhas_de_aviso(passo: dict) -> list[str]:
    """O texto que o `update` imprime; lista vazia quando nao ha chave nem rotina nova."""
    return _linhas_de_chave(passo) + _linhas_de_rotina(passo)


def _linhas_de_rotina(passo: dict) -> list[str]:
    rotinas = passo.get("new_default_routines") or []
    if not rotinas:
        return []
    if passo.get("scheduler_off"):
        chegada = ("are in the default schedule (first check on this install, so they are not necessarily new)"
                   if passo.get("routines_first_check") else "arrived with this update")
        cabeca = (f"{len(rotinas)} scheduled routine(s) {chegada}. None runs now, because agenda_enabled is false "
                  "in config.json; they would run with the scheduler on, because config.json does not set "
                  "agenda_tarefas:")
    elif passo.get("routines_first_check"):
        cabeca = (f"{len(rotinas)} scheduled routine(s) run by default because config.json does not set "
                  "agenda_tarefas (first check on this install, so they are not necessarily new):")
    else:
        cabeca = (f"{len(rotinas)} scheduled routine(s) arrived with this update and will run, because "
                  "config.json does not set agenda_tarefas:")
    linhas = [cabeca]
    linhas += [f"  - {r['nome']} (cron \"{r['cron']}\", action {r['acao']})" for r in rotinas]
    linhas.append("To choose which routines run, write agenda_tarefas in config.json with the ones you keep "
                  "and restart the daemon; docs/lean-profile.md has a ready list.")
    return linhas


def _linhas_de_chave(passo: dict) -> list[str]:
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
    linhas.append("See docs/reference/feature-flags.md and docs/reference/config.md.")
    return linhas
