"""Traz de volta para o disco as notas que o provedor de nuvem tirou de la.

No macOS, o OneDrive e o iCloud com "arquivos sob demanda" trocam a nota por
um marcador vazio (flag SF_DATALESS em st_flags). O daemon nao le esse
marcador, a busca perde a nota e o reindex pode tira-la do indice. Esta
funcao roda pela agenda e pede o download de cada nota assim, sem que o
usuario precise fazer nada.
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

from .extractor import is_dataless, materialize_if_dataless

logger = logging.getLogger("notas_na_nuvem")


def _zeros() -> dict:
    return {"so_na_nuvem": 0, "baixadas": 0, "falharam": 0, "restam": 0}


def _tem_st_flags(vault: Path) -> bool:
    # so o macOS (e BSD) expoe st_flags; fora dele nao ha marcador para baixar
    return hasattr(os.stat(vault), "st_flags")


def _notas(vault: Path):
    for raiz, pastas, arquivos in os.walk(vault):
        pastas[:] = [p for p in pastas if not p.startswith(".")]
        for nome in arquivos:
            if nome.endswith(".md"):
                yield Path(raiz) / nome


def baixar(vault: Path, maximo: int = 200, prazo_s: float = 120.0) -> dict:
    """Baixa ate `maximo` notas que so existem na nuvem, dentro de `prazo_s` no total."""
    saida = _zeros()
    try:
        vault = Path(vault)
        if not vault.is_dir() or not _tem_st_flags(vault):
            return saida
        inicio = time.monotonic()
        achadas = [p for p in _notas(vault) if is_dataless(p)]
        saida["so_na_nuvem"] = len(achadas)
        tentadas = 0
        for p in achadas:
            if tentadas >= maximo:
                break
            resta_s = prazo_s - (time.monotonic() - inicio)
            if resta_s <= 0:
                break
            tentadas += 1
            try:
                ok = materialize_if_dataless(p, timeout=min(10.0, resta_s))
            except Exception as e:  # noqa: BLE001
                logger.warning("falha ao baixar %s: %s", p, e)
                ok = False
            if ok:
                saida["baixadas"] += 1
            else:
                saida["falharam"] += 1
        saida["restam"] = saida["so_na_nuvem"] - saida["baixadas"]
    except Exception as e:  # noqa: BLE001
        logger.warning("baixar notas da nuvem falhou: %s", e)
    return saida
