"""local_task_submit: nome de orcamento desconhecido e run_after com fuso.

09/12/2026. `task` escolhe o teto de tokens; um nome desconhecido caia no
`default` (512) calado, e "synthesis" no lugar de "synthesize" levava 512 em vez
de 2.500. `run_after` era comparado como string com o agora em UTC: um horario
com -03:00 (o fuso do servidor) rodava horas antes, e um texto que nao e ISO
ficava "scheduled" para sempre.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone

import pytest

import delegation_core.server as server
from delegation_core import engine, localqueue


@pytest.fixture(autouse=True)
def fila(tmp_path, monkeypatch):
    monkeypatch.setattr(localqueue, "STORE_PATH", tmp_path / "local_tasks.json")


@pytest.fixture
def em_sao_paulo(monkeypatch):
    if not hasattr(time, "tzset"):
        # No Windows o fuso do processo nao muda pela variavel TZ (o time nao tem tzset): o CI do
        # Office no Windows caia aqui com AttributeError, antes do teste.
        pytest.skip("time.tzset so existe no POSIX")
    monkeypatch.setenv("TZ", "America/Sao_Paulo")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_horario_com_fuso_nao_roda_antes():
    agora = datetime(2026, 12, 9, 8, 50, tzinfo=timezone.utc)
    # 07:50 em -03:00 e 10:50 UTC: duas horas depois de agora. Como string, "07:50-03:00" < "08:50+00:00".
    localqueue.submit("p", run_after="2026-12-09T07:50:00-03:00")
    assert localqueue.claim_next(now=agora.isoformat()) is None
    assert localqueue.claim_next(now=(agora + timedelta(hours=2, minutes=1)).isoformat())["prompt"] == "p"


def test_horario_sem_fuso_e_a_hora_local_do_daemon(em_sao_paulo):
    t = localqueue.submit("p", run_after="2026-12-09T23:00")
    assert t["run_after"] == "2026-12-10T02:00:00+00:00"
    assert localqueue.claim_next(now="2026-12-09T23:30:00+00:00") is None


@pytest.mark.parametrize("ruim", ["tomorrow 3am", "09/12/2026 03:00", "2026-13-01T00:00"])
def test_run_after_que_nao_e_iso_e_recusado(ruim):
    with pytest.raises(ValueError, match="run_after must be an ISO-8601"):
        localqueue.submit("p", run_after=ruim)


def _registro(run_after):
    return {"id": "velho", "status": "scheduled", "prompt": "p", "system": "", "task": "default",
            "submitted_by": "x", "note": "", "created": "2026-01-01T00:00:00+00:00", "run_after": run_after,
            "started": None, "finished": None, "result": None, "error": None}


def test_registro_gravado_antes_com_fuso_compara_pelo_instante():
    # Tarefa que ja estava na fila quando o daemon atualizou: o run_after veio como foi pedido.
    localqueue.STORE_PATH.write_text(json.dumps([_registro("2026-12-09T07:50:00-03:00")]), encoding="utf-8")
    assert localqueue.claim_next(now="2026-12-09T08:50:00+00:00") is None
    assert localqueue.claim_next(now="2026-12-09T10:51:00+00:00")["id"] == "velho"


def test_registro_antigo_que_nao_se_le_segue_a_comparacao_de_antes():
    localqueue.STORE_PATH.write_text(json.dumps([_registro("0000 qualquer")]), encoding="utf-8")
    assert localqueue.claim_next()["id"] == "velho"


def test_tool_recusa_task_desconhecida_e_lista_as_validas(monkeypatch):
    monkeypatch.setattr(server, "_current_client_name", lambda *a: "teste")
    r = json.loads(server.local_task_submit("p", task="synthesis"))
    assert r["error_type"] == "invalid_input" and "synthesize" in r["error"]
    assert localqueue.list_tasks() == []
    ok = json.loads(server.local_task_submit("p", task=" Synthesize "))
    assert "task_id" in ok and localqueue.get(ok["task_id"])["task"] == "synthesize"


def test_tool_diz_que_prompt_vazio_e_run_after_ruim_sao_do_pedido(monkeypatch):
    monkeypatch.setattr(server, "_current_client_name", lambda *a: "teste")
    for kw in ({"prompt": "  "}, {"prompt": "p", "run_after": "amanha"}):
        assert json.loads(server.local_task_submit(**kw))["error_type"] == "invalid_input"


def test_as_tres_tabelas_de_orcamento_tem_os_mesmos_nomes():
    # A tool confere contra _TASK_BUDGETS; os modos cpu e auto usam as outras duas.
    auto = engine._compute_budgets(20.0, 120)
    assert set(engine._TASK_BUDGETS) == set(engine._CPU_TASK_BUDGETS) == set(auto)


def test_docstring_lista_todos_os_nomes():
    doc = server.local_task_submit.__doc__
    assert all(nome in doc for nome in engine._TASK_BUDGETS)


def test_leitura_negada_volta_como_erro_repetivel(monkeypatch):
    """Terceira revisao do PR 314 do fork: submit e cancel levantam LeituraNegada quando a fila nao se le agora;
    a ferramenta devolvia a excecao crua. Agora e `unavailable`, com retryable, e nada foi gravado."""
    def negada(*a, **k):
        raise localqueue.LeituraNegada("local task store not readable now (fake)")
    monkeypatch.setattr(localqueue, "submit", negada)
    monkeypatch.setattr(localqueue, "cancel", negada)
    for r in (server.local_task_submit("p"), server.local_task_cancel("x")):
        r = json.loads(r)
        assert r["retryable"] is True and "not readable now" in r["error"]


def test_troca_negada_na_gravacao_tambem_volta_como_erro_repetivel(monkeypatch):
    """Quinta revisao do PR 314 do fork: a troca negada no _write e um PermissionError comum, nao LeituraNegada."""
    def negada(*a, **k):
        raise PermissionError(13, "denied (fake)")
    monkeypatch.setattr(localqueue, "submit", negada)
    monkeypatch.setattr(localqueue, "cancel", negada)
    for r in (server.local_task_submit("p"), server.local_task_cancel("x")):
        assert json.loads(r)["retryable"] is True

