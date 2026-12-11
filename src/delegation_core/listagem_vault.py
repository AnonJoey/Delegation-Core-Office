"""As notas do vault, sem nada mais: busca, sonho, vigia e historico precisam so disto.

Morava em historico_vault.py, e quem so queria a lista importava o historico
inteiro, que importa o notewriter: era o ciclo busca_hibrida -> historico_vault
-> notewriter -> ... -> busca_hibrida.
"""

from __future__ import annotations

import os
from pathlib import Path


def notas_do_vault(cfg) -> list[str]:
    """Caminhos relativos de toda nota .md nas pastas do vault, sem diretorio oculto."""
    raiz = Path(cfg.vault)
    saida = []
    for pasta in getattr(cfg, "vault_folders", []) or []:
        base = raiz / pasta
        if not base.is_dir():
            continue
        # Por fatia de string, e nao Path(...).relative_to por arquivo: no gss, em
        # 09/12/2026, 81.527 notas, 1,94 s contra 0,03 s, com a mesma lista. Sete
        # chamadores, entre eles tres regras da tarefa `alertas` (a cada 10 min) e a
        # sincronia do indice lexico da busca. O os.walk devolve cada dirpath
        # comecando pelo topo exatamente como foi passado, por isso o corte e pela
        # pasta e nao pela raiz (com o vault em ".", a raiz some do caminho).
        topo = str(base)
        prefixo_base = base.relative_to(raiz).as_posix()
        for dirpath, dirnames, arquivos in os.walk(topo):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            prefixo = prefixo_base + dirpath[len(topo):].replace(os.sep, "/")
            for a in arquivos:
                if a.endswith(".md"):
                    saida.append(f"{prefixo}/{a}")
    return saida
