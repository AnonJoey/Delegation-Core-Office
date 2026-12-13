"""A limpeza do indice que o reindex segurou porque notas demais sumiram de uma vez.

## Por que existe

O reindex apaga do indice os trechos de nota que nao esta mais no disco. Isso e
certo para uma nota apagada de proposito, e destrutivo quando o disco perde
centenas de notas de uma vez: uma pasta renomeada, um cliente de nuvem que
desfez a copia local, um disco montado pela metade. Nesse caso o indice e a
ultima copia do texto, e a limpeza o apagava no reindex seguinte. Visto em
dezembro de 2026, num vault no OneDrive que perdeu as notas de antes de uma
data: os trechos delas sairam do indice junto.

Quando a quantidade passa do limite (`reindex_sumico_minimo` notas e
`reindex_sumico_fracao` do que o indice tem), o reindex indexa o que existe e
nao apaga nada. Este modulo guarda o que ficou retido, o vigia transforma isso
num alerta, e `delegation-core reindex --accept-mass-removal` (ou
`vault_reindex_bg(accept_mass_removal=True)`) solta a limpeza depois que a
pessoa conferiu a lixeira da nuvem e o que ainda da para trazer de volta.

## Criterio de lego

So `json` e `pathlib`. Nao sabe o que e indice nem vault.
"""

from __future__ import annotations

import json
import time
from pathlib import Path


def caminho() -> Path:
    from . import config

    return Path(config.CONFIG_DIR) / "sumico_retido.json"


def passou_do_limite(sumidas: int, no_indice: int, minimo: int, fracao: float) -> bool:
    return sumidas >= max(1, int(minimo)) and sumidas >= float(fracao) * max(no_indice, 1)


def registrar(sumidas: int, no_indice: int, amostra: list[str]) -> dict:
    estado = {"retido_em": time.strftime("%Y-%m-%dT%H:%M:%S"), "notas_sumidas": int(sumidas),
              "notas_no_indice": int(no_indice), "amostra": list(amostra)[:20]}
    alvo = caminho()
    alvo.parent.mkdir(parents=True, exist_ok=True)
    tmp = alvo.with_suffix(".tmp")
    tmp.write_text(json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")
    from .arquivos_json import substituir
    substituir(tmp, alvo)
    return estado


def ler() -> dict | None:
    try:
        return json.loads(caminho().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def limpar() -> None:
    try:
        caminho().unlink()
    except OSError:
        pass
