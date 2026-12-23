"""A ferramenta sincrona de uma tarefa exclusiva corria por fora da exclusividade.

`run_maintenance`, `ingest_folder` e `ingest_configured` (as sincronas) chamavam o
trabalho direto, sem passar pelo registro de `jobs`. Com um `run_maintenance_bg`
em curso (o gancho de inicio de sessao dispara um quando o `_inbox` muda), a
sincrona rodava junto: na prova de 19/12, 3 arquivos do inbox viraram 6 notas e 3
erros. Na outra ordem era igual: o `_bg` pedido durante a sincrona nao via job
nenhum e comecava na hora.

Aqui o trabalho e um boneco que anota quando entra e quando sai. A ordem vem de
eventos (`entrou`, `solta`); o teto dos `wait` e dos `join` so impede teste
pendurado, nao mede tempo.
"""
from __future__ import annotations

import asyncio
import json
import threading

import pytest

import delegation_core.server as server
from delegation_core import jobs


@pytest.fixture
def isolado(monkeypatch, tmp_path):
    """Registro, travas e historico de duracao so deste teste."""
    monkeypatch.setattr(jobs, "_jobs", {})
    monkeypatch.setattr(jobs, "_TRAVAS_FAMILIA", {})
    monkeypatch.setattr(jobs, "_DURATIONS_PATH", tmp_path / "job_durations.json")


class _Boneco:
    """O trabalho das tres familias: anota a ordem e segura quem estiver em `segurar`."""

    def __init__(self, segurar=()):
        self.segurar = set(segurar)
        self.ordem: list[str] = []
        self.entrou = threading.Event()
        self.solta = threading.Event()
        self.quebrar: set[str] = set()

    def _trabalho(self, rotulo: str) -> dict:
        self.ordem.append(f"entra {rotulo}")
        self.entrou.set()
        if rotulo in self.segurar:
            self.solta.wait(30)
        self.ordem.append(f"sai {rotulo}")
        if rotulo in self.quebrar:
            raise RuntimeError(f"quebrou em {rotulo}")
        return {"status": "ok", "feito": rotulo}

    # IngestManager
    def ingest(self, source_path, recursive=True, force=False, exclude=None):
        return self._trabalho(source_path)

    def ingest_configured(self, name="", force=False):
        return self._trabalho(name)


@pytest.fixture
def boneco(isolado, monkeypatch):
    b = _Boneco()
    monkeypatch.setattr(server, "_ingest", b)
    vez = iter(["primeira", "segunda", "terceira"])

    async def _manutencao():
        return b._trabalho(next(vez))

    monkeypatch.setattr(server, "_bg_maintenance_wrapper", _manutencao)
    yield b
    b.solta.set()


def _terminar(jid: str) -> None:
    for t in threading.enumerate():
        if t.name == f"job-{jid}":
            t.join(30)
            assert not t.is_alive(), "a thread do job nao terminou"


#: familia -> (pedido em segundo plano, chamada sincrona, rotulo do 1o, rotulo do 2o)
CASOS = {
    "run_maintenance": (lambda r: server.run_maintenance_bg(),
                        lambda r: server.run_maintenance(), "primeira", "segunda"),
    "ingest_folder": (lambda r: server.ingest_folder_bg(r),
                      lambda r: server.ingest_folder(r), "/a", "/b"),
    "ingest_configured": (lambda r: server.ingest_configured_bg(r),
                          lambda r: server.ingest_configured(r), "a", "b"),
}


@pytest.mark.parametrize("familia", sorted(CASOS))
def test_sincrona_recusa_com_job_da_familia_rodando(boneco, familia):
    em_bg, sincrona, um, dois = CASOS[familia]
    boneco.segurar = {um}

    bg = json.loads(em_bg(um))
    assert boneco.entrou.wait(30)
    r = json.loads(asyncio.run(sincrona(dois)))
    boneco.solta.set()
    _terminar(bg["job_id"])

    # O trabalho da sincrona nao comecou: so o do job aparece.
    assert boneco.ordem == [f"entra {um}", f"sai {um}"]
    assert r["error_type"] == "unavailable" and r["retryable"] is True
    assert r["job_id"] == bg["job_id"] and r["status"] == "running"
    assert familia in r["error"] and bg["job_id"] in r["error"]
    assert jobs.get(bg["job_id"])["status"] == "done"


# Sem `run_maintenance`: ela nao tem argumentos, entao todo pedido e o mesmo pedido e se junta a
# chamada sincrona (test_run_maintenance_bg_junta_pedidos.py). Ate 22/12/2026 este caso passava
# porque a chave do `run_maintenance_bg` levava o endereco da corrotina e nunca era igual a outra.
@pytest.mark.parametrize("familia", sorted(f for f in CASOS if f != "run_maintenance"))
def test_job_pedido_durante_a_sincrona_espera_a_vez(boneco, familia):
    em_bg, sincrona, um, dois = CASOS[familia]
    boneco.segurar = {um}
    resposta: list[str] = []

    t = threading.Thread(target=lambda: resposta.append(asyncio.run(sincrona(um))))
    t.start()
    assert boneco.entrou.wait(30)
    bg = json.loads(em_bg(dois))
    estado_na_hora = bg["status"]
    boneco.solta.set()
    t.join(30)
    assert not t.is_alive()
    _terminar(bg["job_id"])

    assert estado_na_hora == "queued", "o job comecou junto com a chamada sincrona"
    assert boneco.ordem == [f"entra {um}", f"sai {um}", f"entra {dois}", f"sai {dois}"]
    # A sincrona continua devolvendo o resultado do trabalho, como antes.
    assert json.loads(resposta[0]) == {"status": "ok", "feito": um}
    assert jobs.get(bg["job_id"])["result"] == {"status": "ok", "feito": dois}


def test_sincrona_recusa_tambem_com_job_da_familia_na_fila(boneco):
    boneco.segurar = {"/a"}
    a = json.loads(server.ingest_folder_bg("/a"))
    assert boneco.entrou.wait(30)
    b = json.loads(server.ingest_folder_bg("/b"))
    assert b["status"] == "queued"

    r = json.loads(asyncio.run(server.ingest_folder("/c")))
    boneco.solta.set()
    _terminar(a["job_id"])
    _terminar(b["job_id"])

    assert "entra /c" not in boneco.ordem
    assert r["error_type"] == "unavailable" and r["job_id"] in (a["job_id"], b["job_id"])


def test_pedido_igual_durante_a_sincrona_se_junta_a_ela(boneco):
    boneco.segurar = {"/a"}
    resposta: list[str] = []

    t = threading.Thread(target=lambda: resposta.append(asyncio.run(server.ingest_folder("/a"))))
    t.start()
    assert boneco.entrou.wait(30)
    bg = json.loads(server.ingest_folder_bg("/a"))
    boneco.solta.set()
    t.join(30)
    assert not t.is_alive()

    # O mesmo pedido nao roda duas vezes: o id devolvido e o da chamada sincrona.
    assert boneco.ordem == ["entra /a", "sai /a"]
    j = jobs.get(bg["job_id"])
    assert j["status"] == "done" and j["result"] == {"status": "ok", "feito": "/a"}
    assert j["pedidos_coalescidos"] == 1


def test_sincrona_que_quebra_solta_a_familia(boneco):
    boneco.quebrar = {"/a"}
    with pytest.raises(RuntimeError, match="quebrou em /a"):
        asyncio.run(server.ingest_folder("/a"))

    assert jobs.em_andamento("ingest_folder") is None
    assert all(not t.locked() for t in jobs._TRAVAS_FAMILIA.values())
    assert [j["status"] for j in jobs._jobs.values()] in ([], ["error"])

    # E a seguinte roda normalmente.
    assert json.loads(asyncio.run(server.ingest_folder("/b"))) == {"status": "ok", "feito": "/b"}


def test_sem_job_da_familia_a_sincrona_devolve_o_resultado_de_sempre(boneco):
    assert json.loads(asyncio.run(server.ingest_folder("/a"))) == {"status": "ok", "feito": "/a"}
    assert json.loads(asyncio.run(server.ingest_configured("a"))) == {"status": "ok", "feito": "a"}
    assert json.loads(asyncio.run(server.run_maintenance())) == {"status": "ok", "feito": "primeira"}
    assert jobs.running_count() == 0


def test_familia_diferente_nao_segura_a_sincrona(boneco):
    boneco.segurar = {"primeira"}
    bg = json.loads(server.run_maintenance_bg())
    assert boneco.entrou.wait(30)

    r = json.loads(asyncio.run(server.ingest_folder("/a")))
    boneco.solta.set()
    _terminar(bg["job_id"])

    assert r == {"status": "ok", "feito": "/a"}
