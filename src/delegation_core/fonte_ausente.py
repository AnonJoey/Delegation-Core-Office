"""Acerto da busca cuja fonte sumiu do disco vai para depois dos que existem.

## Por que existe

O indice guarda o texto de arquivo ingerido (`ingest_folder`) e de nota do
vault. Quando o arquivo some do disco, os trechos dele continuam no indice:
para nota do vault, ate o reindex seguinte (e ele segura a limpeza quando
somem muitas de uma vez, ver `sumico.py`); para arquivo ingerido, ate alguem
chamar `ingest_forget`. Em dezembro de 2026, num vault no OneDrive, centenas de
transcricoes brutas ingeridas sumiram do disco e continuavam no topo da busca,
acima das notas curadas.

Apagar esses trechos destruiria a ultima copia do texto. Entao a busca so os
reordena: o que existe vem antes, o que sumiu vem depois, marcado
`source_missing`, para quem le saber que o arquivo citado nao esta mais la.

## Criterio de lego

So `pathlib`. Recebe a raiz do vault e a lista de acertos.
"""

from __future__ import annotations

from pathlib import Path, PureWindowsPath


def _existe(raiz: Path, caminho: str) -> bool:
    if not caminho or "://" in caminho:
        return True  # sem caminho de arquivo: nada a conferir
    try:
        p = Path(caminho)
        if not (p.is_absolute() or PureWindowsPath(caminho).is_absolute()):
            p = raiz / caminho
        return p.exists()
    except (OSError, ValueError):
        return True


def presentes_primeiro(vault: Path, hits: list[dict]) -> list[dict]:
    """Os acertos com fonte no disco, na ordem em que vieram; depois os sem fonte, marcados."""
    raiz = Path(vault)
    vivos, sumidos = [], []
    for h in hits:
        if _existe(raiz, str(h.get("path") or "")):
            vivos.append(h)
        else:
            h["source_missing"] = True
            sumidos.append(h)
    return vivos + sumidos
