"""Quantas notas por pasta e no vault inteiro, sem o heartbeat andar pelo disco a cada chamada.

O `get_stats` do `VaultManager` (que o heartbeat chama) contava os `.md` andando
pelo disco duas vezes por chamada: um `rglob` por pasta e o vault inteiro. Cada
entrada de diretorio solta o GIL e precisa pega-lo de volta, e com outra thread
do daemon ocupada em Python puro (o passe de saude do vault, a tarefa de
alertas, o aquecimento da busca) cada volta espera a vez. Medido no gss em
10/12/2026, 81.540 notas, num processo a parte com uma thread ocupada ao lado:
as pastas, de 0,18 s para 26,2 s; o vault inteiro, de 1,29 s para 80,3 s. Na
vida real, um heartbeat durante o passe de saude esperou 16,4 s (09/12, 23h37).

`contagens()` responde com o ultimo resultado. Fresco (`VALIDADE_S`), e ele.
Vencido, e ele tambem, com a idade, e uma thread conta de novo (uma por vault).
Sem resultado nenhum (a abertura do indice), conta na hora. As contas sao as
mesmas de antes, entao o numero nao muda de sentido: so pode estar atrasado, e
a idade vem junto.
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from .notes import contar_notas_markdown

logger = logging.getLogger(__name__)

#: Ate esta idade o resultado guardado vale sem recontar.
VALIDADE_S = 60.0

_guardado: dict[tuple, tuple[float, dict]] = {}
_recontando: set[tuple] = set()
_trava = threading.Lock()


def contar(vault: Path, pastas, excluir: Path | None) -> dict:
    """As contas de sempre, andando pelo disco agora."""
    por_pasta = {}
    for pasta in pastas:
        p = vault / pasta
        # rglob, not glob: indexed_notes counts recursively (reindex_vault uses
        # rglob), so a non-recursive count here undercounted any folder with
        # subfolder notes.
        por_pasta[pasta] = len(list(p.rglob("*.md"))) if p.exists() else 0
    return {"folder_counts": por_pasta, "vault_markdown_files": contar_notas_markdown(vault, excluir)}


def _chave(vault, pastas, excluir) -> tuple:
    return (str(vault), tuple(pastas), str(excluir) if excluir else "")


def _recontar(chave, vault, pastas, excluir) -> None:
    try:
        r = contar(vault, pastas, excluir)
        with _trava:
            _guardado[chave] = (time.monotonic(), r)
    except Exception as e:  # noqa: BLE001 (o proximo pedido tenta de novo)
        logger.warning("recontagem das notas falhou: %s", e)
    finally:
        with _trava:
            _recontando.discard(chave)


def contagens(vault: Path, pastas, excluir: Path | None = None) -> dict:
    """`folder_counts`, `vault_markdown_files` e `files_counted_s_ago` (0 quando contou agora)."""
    vault, pastas = Path(vault), list(pastas or [])
    chave = _chave(vault, pastas, excluir)
    with _trava:
        guardado = _guardado.get(chave)
        if guardado is not None:
            idade = time.monotonic() - guardado[0]
            if idade >= VALIDADE_S and chave not in _recontando:
                _recontando.add(chave)
                threading.Thread(target=_recontar, args=(chave, vault, pastas, excluir),
                                 name="contagem-do-vault", daemon=True).start()
            return {**guardado[1], "files_counted_s_ago": int(idade)}
    r = contar(vault, pastas, excluir)
    with _trava:
        _guardado[chave] = (time.monotonic(), r)
    return {**r, "files_counted_s_ago": 0}


def esquecer() -> None:
    """Para testes e para quem acabou de mudar muita nota de uma vez."""
    with _trava:
        _guardado.clear()
