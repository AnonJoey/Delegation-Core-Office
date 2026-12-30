"""As tarefas agendadas: a lista padrao, os nomes das acoes e o que vale com uma config.

Separado do `vigia` (29/12/2026) porque o `doctor` e o boletim leem o agenda.json fora do daemon e so
precisam saber quais tarefas estao em vigor. Importar o `vigia` para isso fechava ciclos de import.
"""
from __future__ import annotations

from .agenda import tarefas_de_config

TAREFAS_PADRAO = [
    {"nome": "historico-horario", "cron": "17 * * * *", "acao": "historico"},
    {"nome": "alertas", "cron": "*/10 * * * *", "acao": "alertas"},
    {"nome": "reindex-noturno", "cron": "7 4 * * *", "acao": "reindex"},
    {"nome": "podar-historico", "cron": "43 3 * * 0", "acao": "podar_historico",
     "argumentos": {"manter_por_nota": 50}},
    {"nome": "sonho-noturno", "cron": "23 3 * * *", "acao": "sonho", "argumentos": {"dias": 1}},
    {"nome": "boletim-diario", "cron": "13 7 * * *", "acao": "boletim", "argumentos": {"horas": 24}},
    {"nome": "digestao-noturna", "cron": "37 2 * * *", "acao": "digestao", "argumentos": {"maximo": 5}},
    # A noturna sozinha levava meses para esvaziar uma fila de mil transcricoes. Esta anda de hora
    # em hora com lote pequeno e prazo, e sai logo quando nao ha pendente. Fora do expediente desde
    # 28/12/2026 (das 19h as 7h, hora local): cada rodada pode deixar o modelo local, uns 10 GB,
    # ocupado ate 15 min, e numa instalacao medida ela rodava de hora em hora no horario de trabalho.
    # Sao 13 rodadas por dia, contra 24. `so_na_janela`: a maquina que dormiu a noite e acorda
    # as 09:00 nao roda a rodada perdida, espera as 19:27 (sem isso a regra do atraso a disparava
    # no primeiro ciclo do dia, dentro do expediente que o cron evita).
    {"nome": "digestao-continua", "cron": "27 0-7,19-23 * * *", "acao": "digestao",
     "argumentos": {"maximo": 6, "prazo_s": 900, "em_segundo_plano": True}, "so_na_janela": True},
    {"nome": "fatos-noturno", "cron": "47 4 * * *", "acao": "fatos", "argumentos": {"maximo": 40}},
    {"nome": "baixar-notas-da-nuvem", "cron": "*/30 * * * *", "acao": "baixar_nuvem",
     "argumentos": {"maximo": 200}},
]

#: Os nomes que `Vigia.acoes()` devolve. tests/test_tarefas_agenda.py confere que sao os mesmos.
ACOES = frozenset({
    "alertas", "baixar_nuvem", "boletim", "digestao", "fatos", "historico", "lexico", "podar_historico",
    "reindex", "sonho",
})


def tarefas_em_vigor(cfg, acoes) -> tuple[list, list[str]]:
    """A lista da config (ou a padrao) ja conferida: as tarefas que entram na agenda e os erros.

    `acoes`: os nomes de acao que existem. Tarefa com acao que nao existe ficava na agenda:
    `rodar` devolvia erro sem passar por `Agenda.executar`, a ancora nao andava e ela era chamada
    a cada ciclo para sempre, sem falha contada e sem alerta (29/12/2026). Agora sai da agenda
    e vira erro de config, como o cron invalido.
    """
    lista = getattr(cfg, "agenda_tarefas", None)
    tarefas, erros = tarefas_de_config(TAREFAS_PADRAO if lista is None else lista)
    conhecidas = []
    for t in tarefas:
        if t.acao in acoes:
            conhecidas.append(t)
        else:
            erros.append(f"task '{t.nome}': unknown action '{t.acao}' (known: {', '.join(sorted(acoes))}); "
                         "the task was not scheduled")
    return conhecidas, erros


def nomes_em_vigor(cfg) -> set[str]:
    """Os nomes das tarefas que a agenda roda com esta config: na lista, validas e ligadas.

    Para quem le o agenda.json fora do daemon (doctor, boletim). A entrada da tarefa desligada ou
    tirada da lista continua no arquivo, com `falhas_seguidas` que nunca mais zera: sem este
    filtro a falha antiga acusava para sempre.
    """
    tarefas, _ = tarefas_em_vigor(cfg, ACOES)
    return {t.nome for t in tarefas if t.ligada}
