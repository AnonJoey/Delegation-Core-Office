"""O registro dos grafos construidos (graphs_registry.json): ler e gravar, nada mais."""

from __future__ import annotations

import json
import logging

from . import locking

logger = logging.getLogger("graphbridge")


class RegistroIlegivel(OSError):
    """O graphs_registry.json existe e nao deu para ler. Quem ia gravar para aqui.

    Ate 22/12/2026 o `atualizar_registro` lia com a mesma leitura de quem so consulta, que devolve
    `{}` em qualquer falha: com UMA leitura negada no fim de um build, o registro de todos os grafos
    era trocado por um so com o grafo novo. A mesma classe do `ArmazemIlegivel` do tracker.py;
    `transitorio` separa a leitura negada agora do conteudo que nao se le.
    """

    def __init__(self, mensagem: str, transitorio: bool):
        super().__init__(mensagem)
        self.transitorio = transitorio


def _load_registry(cfg, para_gravar: bool = False) -> dict:
    """O registro, ou `{}` quando o arquivo nao serve. `para_gravar`: quem vai gravar de volta; para
    esse, arquivo que existe e nao da para ler levanta `RegistroIlegivel`. Ausente ou em branco e `{}`."""
    path = cfg.graphs_registry_path
    try:
        if not path.exists():
            return {}
        texto = path.read_text(encoding="utf-8")
        return json.loads(texto) if texto.strip() or not para_gravar else {}
    except Exception as e:
        logger.warning("Could not load graphs registry: %s", e)
        if para_gravar:
            transitorio = isinstance(e, OSError)
            raise RegistroIlegivel(
                f"graphs registry at {path} exists but could not be read ({e}); nothing was written. "
                + ("Try again." if transitorio else "Fix the file or move it aside, then try again."),
                transitorio) from e
        return {}


def _save_registry(cfg, registry: dict) -> None:
    """Written in place, without a temporary file and os.replace, on purpose: the registry's readers
    (vigia, atencao, codigo_vault, doctor) do not take the lock, and on Windows os.replace is refused
    while a reader has the file open (review of fork PR 309). Writers already go through the lock in
    `atualizar_registro`."""
    cfg.graphs_dir.mkdir(parents=True, exist_ok=True)
    cfg.graphs_registry_path.write_text(json.dumps(registry, indent=2), encoding="utf-8")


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
        lambda: _load_registry(cfg, para_gravar=True),
        lambda registro: _save_registry(cfg, registro),
        _modificar,
    )
