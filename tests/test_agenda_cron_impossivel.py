"""Uma tarefa com data impossivel (31 de fevereiro) derrubava a agenda inteira.

`0 0 31 2 *` passava em `Cron.ler` (31 esta dentro de 1-31, 2 dentro de 1-12) e
so `proxima` descobria, depois de varrer cinco anos, que a data nao existe. Como
`Agenda.devidas` calcula a proxima de cada tarefa dentro do mesmo laco, a excecao
de UMA tarefa saia do laco: nenhuma tarefa rodava mais (reindex, alertas,
historico, digestao), e `proximas`, que o `schedule_list` e o painel chamam,
quebrava do mesmo jeito. So acontece com `agenda_tarefas` escrita a mao.

Dois consertos, cada um com teste proprio: o cron que nunca dispara e recusado na
leitura (e por isso aparece nos erros de config), e uma tarefa cujo cron nao da
para calcular fica de fora sem levar as outras junto.
"""
from __future__ import annotations

from datetime import datetime as D

import pytest

from delegation_core.agenda import Agenda, Cron, CronInvalido, Tarefa, tarefas_de_config


@pytest.mark.parametrize("ruim", ["0 0 31 2 *", "0 0 30 2 *", "0 0 30-31 2 *", "0 0 31 4,6,9,11 *",
                                  "*/5 * 31 2,4 *"])
def test_cron_que_nunca_dispara_e_recusado_na_leitura(ruim):
    with pytest.raises(CronInvalido) as e:
        Cron.ler(ruim)
    assert "dia do mes" in str(e.value)


@pytest.mark.parametrize("bom", [
    "0 0 29 2 *",       # so em ano bissexto, mas existe
    "0 0 31 * *",
    "0 0 31 1,2 *",     # janeiro tem 31
    "0 0 30 2,4 *",     # abril tem 30
    "0 0 31 2 1",       # dia e semana restritos valem por OU: toda segunda de fevereiro
    "0 0 28-31 2 *",    # 28 existe
])
def test_cron_que_dispara_alguma_vez_continua_aceito(bom):
    assert Cron.ler(bom).proxima(D(2026, 1, 1)) > D(2026, 1, 1)


def test_tarefas_de_config_recusa_a_data_impossivel_e_fica_com_as_outras():
    ok, erros = tarefas_de_config([
        {"nome": "reindex", "cron": "*/30 * * * *", "acao": "reindex"},
        {"nome": "nunca", "cron": "0 0 31 2 *", "acao": "x"},
        {"nome": "historico", "cron": "0 * * * *", "acao": "historico"},
    ])
    assert [t.nome for t in ok] == ["reindex", "historico"]
    assert len(erros) == 1 and erros[0].startswith("tarefa 1:") and "dia do mes" in erros[0]


@pytest.fixture
def agenda(tmp_path):
    """Montada direto, sem passar pela validacao da config: a tarefa ruim chega ate a agenda."""
    return Agenda(tmp_path / "agenda.json", [Tarefa("nunca", "0 0 31 2 *", "x"),
                                             Tarefa("hist", "0 * * * *", "historico")])


def test_tarefa_com_cron_ruim_nao_impede_as_outras_de_rodar(agenda):
    assert agenda.devidas(D(2026, 9, 27, 0, 30)) == []  # primeira vez so ancora
    assert [t.nome for t in agenda.devidas(D(2026, 9, 27, 1, 0))] == ["hist"]


def test_tarefa_com_cron_ruim_nao_quebra_a_listagem(agenda):
    agenda.devidas(D(2026, 9, 27, 0, 30))
    p = {d["nome"]: d for d in agenda.proximas(D(2026, 9, 27, 0, 30))}
    assert p["hist"]["proxima"] == "2026-09-27T01:00" and "erro" not in p["hist"]
    assert p["nunca"]["proxima"] is None and "dia do mes" in p["nunca"]["erro"]


@pytest.mark.parametrize("ancora", ["ontem", "", None, 7, "2026-12-01T00:00:00+00:00"])
def test_ancora_ilegivel_nao_para_as_outras_tarefas(tmp_path, ancora):
    """`"ancora": "ontem"` no agenda.json levantava ValueError no laco: nenhuma tarefa rodava (29/12/2026)."""
    import json
    arq = tmp_path / "agenda.json"
    arq.write_text(json.dumps({"torta": {"ancora": ancora}, "boa": {"ancora": "2026-12-01T00:00:00"}}))
    a = Agenda(arq, [Tarefa("torta", "0 * * * *", "x"), Tarefa("boa", "0 * * * *", "x")])
    agora = D(2026, 12, 1, 5, 30)
    assert "boa" in [t.nome for t in a.devidas(agora)]
    assert {p["nome"] for p in a.proximas(agora)} == {"torta", "boa"}
