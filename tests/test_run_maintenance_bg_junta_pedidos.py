"""Dois `run_maintenance_bg` iguais nunca se juntavam: a manutencao rodava duas vezes.

`jobs.submit` junta o pedido de uma tarefa exclusiva ao job da mesma familia que
ja esta em curso com os MESMOS argumentos (o gancho de inicio de sessao dispara
um `run_maintenance_bg` cada vez que o `_inbox` muda). A ferramenta submetia
`(asyncio.run, <corrotina ja criada>)`, e a chave de argumentos leva o `str` de
cada um: `<coroutine object ... at 0x7f...>`, com o endereco, diferente a cada
chamada. O segundo pedido entrava em `queued` e rodava a manutencao inteira de
novo depois do primeiro.

Agora a ferramenta submete uma funcao sem argumentos, que cria a corrotina
dentro da thread do job: a chave e a mesma para todo pedido, e o pedido
absorvido nao cria corrotina nenhuma (nao sobra `coroutine ... was never
awaited`).

A ordem vem de eventos (`entrou`, `solta`); o teto dos `wait` e dos `join` so
impede teste pendurado, nao mede tempo.
"""
from __future__ import annotations

import asyncio
import gc
import json
import threading
import warnings

import pytest

import delegation_core.server as server
from delegation_core import jobs


@pytest.fixture
def manutencao(monkeypatch, tmp_path):
    """Registro de jobs so deste teste, e uma manutencao falsa que espera o `solta`."""
    monkeypatch.setattr(jobs, "_jobs", {})
    monkeypatch.setattr(jobs, "_TRAVAS_FAMILIA", {})
    monkeypatch.setattr(jobs, "_DURATIONS_PATH", tmp_path / "job_durations.json")

    class _Manutencao:
        def __init__(self):
            self.rodadas = 0
            self.entrou = threading.Event()
            self.solta = threading.Event()

        async def rodar(self) -> dict:
            self.rodadas += 1
            n = self.rodadas
            self.entrou.set()
            self.solta.wait(30)
            return {"status": "ok", "rodada": n}

    m = _Manutencao()
    monkeypatch.setattr(server, "_bg_maintenance_wrapper", m.rodar)
    yield m
    m.solta.set()
    for t in threading.enumerate():
        if t.name.startswith("job-"):
            t.join(30)


def _terminar(jid: str) -> None:
    for t in threading.enumerate():
        if t.name == f"job-{jid}":
            t.join(30)
            assert not t.is_alive(), "a thread do job nao terminou"


def test_segundo_pedido_igual_devolve_o_job_do_primeiro(manutencao):
    with warnings.catch_warnings(record=True) as avisos:
        warnings.simplefilter("always")
        a = json.loads(server.run_maintenance_bg())
        assert manutencao.entrou.wait(30)
        b = json.loads(server.run_maintenance_bg())
        manutencao.solta.set()
        _terminar(a["job_id"])
        _terminar(b["job_id"])
        gc.collect()

    assert b["job_id"] == a["job_id"], "o segundo pedido virou outro job: a manutencao roda de novo"
    assert b["status"] == "running"
    assert manutencao.rodadas == 1
    j = jobs.get(a["job_id"])
    assert j["status"] == "done" and j["result"] == {"status": "ok", "rodada": 1}
    assert j["pedidos_coalescidos"] == 1, "o pedido absorvido tem de aparecer no job"
    assert [str(w.message) for w in avisos if "never awaited" in str(w.message)] == []


def test_pedido_durante_a_manutencao_sincrona_se_junta_a_ela(manutencao):
    """A mesma regra do `ingest_folder_bg` igual durante o `ingest_folder` sincrono."""
    resposta: list[str] = []
    t = threading.Thread(target=lambda: resposta.append(asyncio.run(server.run_maintenance())))
    t.start()
    assert manutencao.entrou.wait(30)
    bg = json.loads(server.run_maintenance_bg())
    manutencao.solta.set()
    t.join(30)
    assert not t.is_alive()
    _terminar(bg["job_id"])

    assert manutencao.rodadas == 1, "a manutencao rodou de novo depois da chamada sincrona"
    assert json.loads(resposta[0]) == {"status": "ok", "rodada": 1}
    j = jobs.get(bg["job_id"])
    assert j["status"] == "done" and j["result"] == {"status": "ok", "rodada": 1}
    assert j["pedidos_coalescidos"] == 1


def test_pedido_depois_de_a_manutencao_terminar_roda_de_novo(manutencao):
    manutencao.solta.set()
    a = json.loads(server.run_maintenance_bg())
    _terminar(a["job_id"])

    b = json.loads(server.run_maintenance_bg())
    _terminar(b["job_id"])

    assert b["job_id"] != a["job_id"], "o job terminado nao absorve pedido novo"
    assert manutencao.rodadas == 2
    assert jobs.get(b["job_id"])["result"] == {"status": "ok", "rodada": 2}
