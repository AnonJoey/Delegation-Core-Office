"""Saude do vault sem esperar o passe inteiro, para quem so precisa do numero.

`VaultManager.get_health_summary()` guarda o resultado por 5 minutos e, vencido,
refaz o passe sobre o vault inteiro. No servidor (81.549 notas, 09/12/2026) o
passe leva ~21 s, e o heartbeat do inicio de sessao quase sempre encontra o
cache vencido: o `usage_report` de 7 dias deu p50 de 21,7 s para o heartbeat, e
uma chamada com o cache valido levou ~3 s. O escopo padrao da busca tambem le a
saude, para saber se o vault e quase todo gerado.

`resumo()` responde na hora com o ultimo resultado gravado, mesmo vencido, e o
refaz numa thread. A resposta vencida diz a idade (`stale_seconds`) e que esta
sendo refeita (`refreshing`). Sem cache, de outro vault, ou com a raiz do vault
fora do ar, cai no caminho de sempre: o vault ausente tem de aparecer na hora,
nao depois de um numero antigo que diz que esta tudo bem.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from .config import vault_health_cache

logger = logging.getLogger("saude_sem_espera")

#: O mesmo prazo do cache do `get_health_summary`.
VALIDADE = 300
_refazendo = threading.Lock()


def resumo(vault, force: bool = False) -> dict:
    if force:
        return vault.get_health_summary(force=True)
    raiz = getattr(getattr(vault, "cfg", None), "vault", None)
    if raiz is None or not Path(raiz).is_dir():
        return vault.get_health_summary()
    try:
        guardado = json.loads(vault_health_cache().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return vault.get_health_summary()
    if not isinstance(guardado, dict) or guardado.get("vault_path") != str(raiz):
        return vault.get_health_summary()
    idade = time.time() - float(guardado.get("computed_at_ts") or 0)
    if idade < VALIDADE:
        return vault.get_health_summary()
    refazer_em_fundo(vault)
    guardado.pop("computed_at_ts", None)
    guardado.pop("vault_path", None)
    guardado["stale_seconds"] = int(idade)
    guardado["refreshing"] = True
    return guardado


def refazer_em_fundo(vault) -> bool:
    """Refaz a saude numa thread. False se ja ha uma refazendo."""
    if not _refazendo.acquire(blocking=False):
        return False

    def roda():
        try:
            vault.get_health_summary(force=True)
        except Exception as e:  # noqa: BLE001 (o proximo pedido tenta de novo)
            logger.warning("saude em fundo falhou: %s", e)
        finally:
            _refazendo.release()

    threading.Thread(target=roda, name="saude-em-fundo", daemon=True).start()
    return True
