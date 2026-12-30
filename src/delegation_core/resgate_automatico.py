"""Resgate automatico, uma vez, das notas que o historico guardou e o vault perdeu.

Roda no fim do `update`, sem a pessoa pedir. Le o historico (a raiz atual e a
pasta antiga de dentro do vault, se houver) e grava as notas perdidas numa
pasta fora do vault, na home. Nao mexe no vault. Deixa um marcador em
CONFIG_DIR e so roda de novo quando o numero de blobs mudar.
"""

from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path

from . import config
from .historico.resgate import resgatar

log = logging.getLogger(__name__)

NOME_DA_PASTA = "Notas recuperadas pelo delegation-core"

LEIA_ME = """Notas recuperadas pelo delegation-core

Estas notas estavam guardadas no historico de notas do delegation-core e nao
existem mais no seu vault. Elas foram copiadas para esta pasta para voce
conferir com calma.

Nada foi mexido no seu vault: nenhuma nota foi criada, apagada ou alterada la.
Se quiser alguma nota de volta, copie o arquivo daqui para o vault.

A subpasta _sem_caminho guarda notas cujo lugar original no vault nao era
conhecido; o nome do arquivo vem do titulo da nota.
"""


def _marcador() -> Path:
    return Path(config.CONFIG_DIR) / "resgate_automatico.json"


def ler_marcador() -> dict | None:
    try:
        return json.loads(_marcador().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _gravar_marcador(dados: dict) -> None:
    m = _marcador()
    m.parent.mkdir(parents=True, exist_ok=True)
    m.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")


def _origens(cfg) -> list[Path]:
    origens = [config.raiz_do_historico(cfg)]
    antiga = config.pasta_antiga_do_historico(cfg)
    if antiga is not None:
        origens.append(antiga)
    return origens


def rodar(cfg, destino_base: Path | None = None) -> dict | None:
    """Roda o resgate uma vez. Devolve o marcador gravado, ou None se nao rodou ou falhou."""
    try:
        return _rodar(cfg, destino_base)
    except Exception:  # nunca derruba quem chamou
        log.exception("resgate automatico falhou")
        return None


def _contar_blobs(origens: list[Path]) -> int:
    """Quantos blobs distintos as origens guardam, sem abrir nenhum (so lista pastas)."""
    vistos: set[str] = set()
    for origem in origens:
        objetos = origem / "objetos" if (origem / "objetos").is_dir() else None
        if objetos is None:
            continue
        for sub in objetos.iterdir():
            if sub.is_dir():
                vistos.update(sub.name + a.name for a in sub.iterdir() if not a.name.endswith(".tmp"))
    return len(vistos)


def _rodar(cfg, destino_base: Path | None) -> dict | None:
    vault = Path(cfg.vault).expanduser().resolve()
    # So onde a nuvem perde notas. Fora de pasta sincronizada, nota que sumiu
    # quase sempre foi apagada de proposito, e o resgate manual (recover-notes)
    # continua a disposicao.
    if not config.em_pasta_sincronizada(vault):
        return None
    # Uma pasta so, sem data: o resgatar nunca sobrescreve, entao uma rodada
    # seguinte so acrescenta o que ainda nao esta la. Com uma pasta por dia,
    # cada update copiava de novo as mesmas notas.
    destino = Path(destino_base) if destino_base is not None else Path.home() / NOME_DA_PASTA
    d = destino.expanduser().resolve()
    if d == vault or vault in d.parents or d in vault.parents:
        log.info("resgate automatico: destino %s cruza o vault, nao roda", d)
        return None
    origens = _origens(cfg)
    blobs = _contar_blobs(origens)
    anterior = ler_marcador()
    if anterior is not None and anterior.get("blobs") == blobs and not anterior.get("ilegiveis"):
        return None
    # uma leitura so do historico e do vault: o resgatar so cria a pasta se gravar algo
    r = resgatar(origens, destino=d, vault=vault, gravar=True)
    if r["gravadas"]:
        leia = d / "LEIA-ME.txt"
        if not leia.exists():
            leia.write_text(LEIA_ME, encoding="utf-8")
    dados = {"data": date.today().isoformat(), "blobs": blobs,
             "com_caminho": r["com_caminho"], "sem_caminho": r["sem_caminho"],
             # so na nuvem ou presa por outro programa: a rodada seguinte tenta de novo
             "ilegiveis": r["ilegiveis"],
             "gravadas": r["gravadas"], "ja_na_pasta": r["ja_no_destino"],
             "destino": str(d) if d.is_dir() else None}
    if anterior is not None and anterior.get("blobs") == blobs and not r["gravadas"]:
        # nova tentativa dos ilegiveis que nada achou: o aviso das notas ja recuperadas continua valendo
        dados |= {k: anterior[k] for k in ("data", "gravadas", "destino") if k in anterior}
    _gravar_marcador(dados)
    return dados
