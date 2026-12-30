"""A lista de acoes do modulo separado e a do Vigia nao podem divergir."""
from delegation_core.tarefas_agenda import ACOES, TAREFAS_PADRAO
from delegation_core.vigia import Vigia


def test_as_acoes_sao_as_que_o_vigia_roda():
    assert ACOES == set(Vigia.acoes(None))


def test_toda_tarefa_padrao_usa_uma_acao_que_existe():
    assert {t["acao"] for t in TAREFAS_PADRAO} <= ACOES
