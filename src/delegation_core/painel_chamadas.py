"""Recent MCP tool calls for the Vigia waterfall timeline.

Reads the usage ledger (`livro_mcp`), which records each finished call: end timestamp, tool,
client, duration in seconds, output characters, and error_type when present.
"""

from __future__ import annotations

import time

from . import erros

MINUTOS_MAX = 24 * 60
LIMITE_MAX = 200


def chamadas(cfg, minutos: int = 30, limite: int = 80, agora: float | None = None) -> dict:
    from .livro_mcp import livro

    lv = livro(cfg)
    if lv is None:
        return erros.desligado("usage ledger is disabled (livro_enabled=false)")
    minutos = max(1, min(int(minutos), MINUTOS_MAX))
    limite = max(1, min(int(limite), LIMITE_MAX))
    agora = time.time() if agora is None else agora
    desde = agora - minutos * 60
    # Fetch one more than `limite` so `cortado` is true only when calls were actually omitted.
    linhas = lv.recentes(desde=desde, limite=limite + 1)
    cortado = len(linhas) > limite
    linhas = linhas[-limite:]
    saida = []
    for c in linhas:
        fim = c["em"]
        inicio = fim - max(0.0, c["segundos"])
        saida.append({
            "ferramenta": c["ferramenta"], "cliente": c["cliente"] or "--",
            "inicio_ha_s": round(agora - inicio, 3), "fim_ha_s": round(agora - fim, 3),
            "segundos": round(c["segundos"], 3), "chars_saida": c["chars_saida"],
            "erro": c["erro"], "espera_s": None if c["espera"] is None else round(c["espera"], 3),
        })
    janela = max((s["inicio_ha_s"] for s in saida), default=0.0)
    return {"minutos": minutos, "limite": limite, "chamadas": saida, "janela_s": round(janela, 3),
            "com_erro": sum(1 for s in saida if s["erro"]), "cortado": cortado}
