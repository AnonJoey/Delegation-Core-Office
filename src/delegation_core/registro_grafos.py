"""O registro dos grafos construidos (graphs_registry.json): ler e gravar, nada mais."""

from __future__ import annotations

import json
import logging

from . import locking
from .arquivos_json import gravar_json

logger = logging.getLogger("graphbridge")


def _load_registry(cfg) -> dict:
    path = cfg.graphs_registry_path
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except Exception as e:
        logger.warning("Could not load graphs registry: %s", e)
        return {}


def _save_registry(cfg, registry: dict) -> None:
    """By temporary file and os.replace (`arquivos_json.gravar_json`): a process that dies midway does
    not leave a half registry, which `_load_registry` would read as {} and the next save would overwrite."""
    cfg.graphs_dir.mkdir(parents=True, exist_ok=True)
    gravar_json(cfg.graphs_registry_path, registry)


def atualizar_registro(cfg, modificar) -> dict:
    """Ler, modificar e gravar o registro sob uma trava so (`locking.ler_modificar_escrever`).

    `modificar` recebe o registro como esta no disco agora e o altera no lugar (ou devolve outro).
    O `build_graph` lia o registro, arquivava as notas no vault (98,5% do build, minutos num vault
    grande) e gravava a copia que tinha lido: medido em 13/12/2026, dois builds de repositorios
    diferentes ao mesmo tempo terminavam com um so no registro (3 de 3), os dois respondendo ok.
    """
    cfg.graphs_dir.mkdir(parents=True, exist_ok=True)

    def _modificar(registro: dict) -> dict:
        novo = modificar(registro)
        return registro if novo is None else novo

    return locking.ler_modificar_escrever(
        cfg.graphs_registry_path,
        lambda: _load_registry(cfg),
        lambda registro: _save_registry(cfg, registro),
        _modificar,
    )
