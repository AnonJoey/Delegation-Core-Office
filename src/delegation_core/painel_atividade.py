"""Daily vault activity heatmap data for the Instance tab, built from note history.

Counts real note versions per day, separating agent writes from other edits, and excluding:
- pre-edit/pre-restore safety snapshots (`antes de...`), which duplicate the actual edit;
- the first version of every note recorded on the very first day of history (initial vault scan).
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta

from . import erros, historico_vault

SEMANAS_MAX = 53


def _dia(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).date().isoformat()


def atividade(cfg, semanas: int = 26, agora: float | None = None) -> dict:
    h = historico_vault.abrir(cfg)
    if h is None:
        return erros.desligado("note history is disabled (historico_enabled=false)")
    semanas = max(1, min(int(semanas), SEMANAS_MAX))
    agora = time.time() if agora is None else agora
    hoje = datetime.fromtimestamp(agora).date()
    # Start the grid on a Monday so every column is a complete week.
    inicio = hoje - timedelta(days=hoje.weekday() + 7 * (semanas - 1))
    desde = datetime.combine(inicio, datetime.min.time()).timestamp()
    primeiro, linhas = h.registros_desde(desde)
    dia_da_primeira_varredura = _dia(primeiro) if primeiro is not None else None
    por_dia: dict[str, dict[str, int]] = {}
    fora = {"antes": 0, "primeira_varredura": 0}
    for quando, origem, e_primeira in linhas:
        if (origem or "").startswith("antes de"):
            fora["antes"] += 1
            continue
        dia = _dia(quando)
        if e_primeira and dia == dia_da_primeira_varredura:
            fora["primeira_varredura"] += 1
            continue
        grupo = "agentes" if (origem or "").startswith("agente:") else "outras"
        por_dia.setdefault(dia, {"agentes": 0, "outras": 0})[grupo] += 1
    dias = []
    d = inicio
    while d <= hoje:
        c = por_dia.get(d.isoformat(), {"agentes": 0, "outras": 0})
        dias.append({"dia": d.isoformat(), "agentes": c["agentes"], "outras": c["outras"]})
        d += timedelta(days=1)
    return {
        "semanas": semanas, "inicio": inicio.isoformat(), "hoje": hoje.isoformat(),
        "dias": dias,
        "total": {"agentes": sum(x["agentes"] for x in dias), "outras": sum(x["outras"] for x in dias)},
        "fora_da_conta": fora,
        "historico_desde": dia_da_primeira_varredura,
    }
