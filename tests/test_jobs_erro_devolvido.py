"""Job cuja funcao DEVOLVE o erro, em vez de levantar, termina como erro.

O contrato de erro do projeto e devolver `{"error": ...}` (a ingestao de um caminho que nao
existe, por exemplo). O registro so marcava `error` quando a funcao levantava: o job ficava
`status: "done"` com `error: None`, quem olhava so o `status` do `task_status` lia sucesso, e a
duracao da recusa (decimos de segundo) entrava na mediana de `typical_seconds` como execucao
bem-sucedida. Medido em 25/12/2026:
`jobs.submit("teste", lambda: {"error": "Path not found: /nao/existe"})` dava
`{'status': 'done', 'result': {'error': ...}, 'error': None}`.

O fim do job vem do `join` da thread dele, nao de espera com relogio.
"""
from __future__ import annotations

import threading

import pytest

from delegation_core import jobs

RECUSA = {"error": "Path not found: /nao/existe", "code": "not_found"}


@pytest.fixture(autouse=True)
def isolado(monkeypatch, tmp_path):
    """Registro, travas e historico de duracao so deste teste."""
    monkeypatch.setattr(jobs, "_jobs", {})
    monkeypatch.setattr(jobs, "_TRAVAS_FAMILIA", {})
    monkeypatch.setattr(jobs, "_DURATIONS_PATH", tmp_path / "job_durations.json")


def _terminado(job_id: str) -> dict:
    for t in threading.enumerate():
        if t.name == f"job-{job_id}":
            t.join(30)
            assert not t.is_alive(), "o job nao terminou"
    return jobs.get(job_id)


def test_job_que_devolve_erro_termina_como_erro_e_guarda_o_resultado():
    j = _terminado(jobs.submit("tarefa_de_teste", lambda: dict(RECUSA)))
    assert j["status"] == "error", "quem olha so o status leria sucesso"
    assert j["error"] == "Path not found: /nao/existe"
    assert j["result"] == RECUSA, "o resultado continua inteiro, com os campos alem do erro"
    assert j["finished"]


def test_duracao_de_job_que_devolveu_erro_nao_entra_na_mediana():
    _terminado(jobs.submit("tarefa_de_teste", lambda: dict(RECUSA)))
    assert jobs._load_durations() == {}
    assert jobs.typical_seconds("tarefa_de_teste") is None
    _terminado(jobs.submit("tarefa_de_teste", lambda: {"indexed": 3, "errors": []}))
    assert len(jobs._load_durations()["tarefa_de_teste"]) == 1, "a execucao que deu certo continua contando"


@pytest.mark.parametrize("resultado", [
    {"error": None, "indexed": 1},
    {"error": "", "indexed": 1},
    {"indexed": 1, "errors": ["a.pdf: ilegivel"]},
    {"name": "g", "filed_to_vault": {"error": "sem pasta"}},
    [{"error": "x"}],
    '{"error": "texto, nao dict"}',
    42,
    None,
])
def test_so_o_erro_do_contrato_muda_o_desfecho(resultado):
    """Chave `error` vazia, erro parcial em `errors` ou erro aninhado nao sao a recusa do trabalho."""
    j = _terminado(jobs.submit("tarefa_de_teste", lambda: resultado))
    assert (j["status"], j["error"], j["result"]) == ("done", None, resultado)
    assert len(jobs._load_durations()["tarefa_de_teste"]) == 1


def test_chamada_sincrona_exclusiva_que_devolve_erro_fica_registrada_como_erro():
    """`rodar_exclusivo` registra a chamada sincrona como job: quem for mandado a ela pelo
    `task_status` (a recusa por familia ocupada da o id) tem de ler o mesmo desfecho."""
    assert jobs.rodar_exclusivo("ingest_folder", lambda: dict(RECUSA)) == RECUSA
    (j,) = jobs._jobs.values()
    assert (j["status"], j["error"], j["result"]) == ("error", "Path not found: /nao/existe", RECUSA)
    assert jobs.rodar_exclusivo("ingest_folder", lambda: {"indexed": 1}) == {"indexed": 1}
    assert [x["status"] for x in jobs._jobs.values()] == ["error", "done"], "a familia ficou livre"
