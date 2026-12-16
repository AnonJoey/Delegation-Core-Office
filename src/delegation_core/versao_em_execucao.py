"""Qual codigo o daemon carregou: a versao do pacote e o commit, lidos na partida.

O heartbeat nao dizia a versao. Depois de um deploy, a unica conferencia era
ler o checkout no disco, e isso diz o que esta la agora, nao o que o processo
carregou: um checkout trocado sem restart (ou um restart que falhou) engana.
Por isso o commit e lido uma vez, na partida do daemon (`run_server` chama
`fixar`), e o heartbeat devolve o que foi guardado.

A origem segue a do `delegation-core status`: `installer.source_root()`, ou o
proprio checkout quando a instalacao e editavel. Numa instalacao que copia o
codigo para site-packages, o commit e o da fonte de onde ela veio, e
`editable: false` avisa que o codigo instalado pode diferir dele.
"""

from __future__ import annotations

from pathlib import Path

import delegation_core

_NA_PARTIDA: dict | None = None


def ler() -> dict:
    origem = Path(delegation_core.__file__).resolve().parent
    editavel = not any(p == "site-packages" for p in origem.parts)
    saida = {"package": delegation_core.__version__, "commit": None, "branch": None,
             "editable": editavel}
    try:
        from . import installer
        proprio = origem.parents[1] if editavel and len(origem.parts) > 2 else None
        raiz = proprio if proprio is not None and installer.is_git_checkout(proprio) else installer.source_root()
        if raiz is not None and installer.is_git_checkout(raiz):
            codigo, commit = installer._git(raiz, "rev-parse", "--short", "HEAD")
            if codigo == 0 and commit.strip():
                saida["commit"] = commit.strip()
                _, ramo = installer._git(raiz, "rev-parse", "--abbrev-ref", "HEAD")
                saida["branch"] = ramo.strip() or None
    except Exception:  # versao e informacao; nunca derruba a partida nem o heartbeat
        pass
    return saida


def fixar() -> dict:
    global _NA_PARTIDA
    _NA_PARTIDA = ler()
    return _NA_PARTIDA


def na_partida() -> dict:
    if _NA_PARTIDA is not None:
        return _NA_PARTIDA
    return {"package": delegation_core.__version__, "commit": None, "branch": None,
            "detail": "commit not recorded: this process did not start through run_server"}
