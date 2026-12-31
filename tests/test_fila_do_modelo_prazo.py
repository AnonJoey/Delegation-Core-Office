"""A espera por uma vaga na fila do modelo local tem prazo, e uma espera cancelada nao leva a vaga.

Ate 22/12/2026 quem nao achava vaga chamava `gate.acquire()` numa thread do executor, sem prazo: o prazo
de leitura do pedido so comeca depois que o pedido HTTP sai, e quem esta na fila ainda nao mandou nada.
E a thread nao e cancelavel: se a corrotina que a esperava era cancelada, a thread seguia viva, pegava a
vaga quando ela abrisse e ninguem a devolvia.
"""
from __future__ import annotations

import asyncio

import httpx
import pytest

from delegation_core import engine as E
from delegation_core.config import Config


@pytest.fixture(autouse=True)
def fila_limpa(monkeypatch):
    E._reset_queue_for_tests()

    class _Resposta:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": "ok"}}]}

    async def post(self, url, **kw):
        return _Resposta()

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(E.DelegationEngine, "ensure_running", lambda self, force=False: asyncio.sleep(0, result=True))
    yield
    E._reset_queue_for_tests()


def _cfg(**kw) -> Config:
    return Config(vault_path="/tmp", llama_binary="x", llama_model="y", engine_mode="local",
                  llama_queue_concurrency=1, **kw)


def test_fila_que_nao_anda_levanta_erro_claro_no_prazo():
    cfg = _cfg(llama_queue_wait_sec=1)
    eng = E.DelegationEngine(cfg)
    vaga = E._gate(1)
    assert vaga.acquire(blocking=False)             # um pedido que nunca devolve a vaga
    with pytest.raises(E.FilaParada) as erro:
        asyncio.run(eng.invoke("p", task="digestao"))
    assert isinstance(erro.value, E.ServidorTravado)  # a digestao para a fila, sem contar falha
    assert "queue did not move" in str(erro.value) and "1s" in str(erro.value)
    assert "llama_queue_wait_sec" in str(erro.value)
    assert E.queue_stats() == {"waiting": 0, "running": 0}
    vaga.release()
    assert asyncio.run(eng.invoke("p", task="digestao")) == "ok"   # a fila volta a andar


def test_espera_cancelada_nao_leva_a_vaga():
    eng = E.DelegationEngine(_cfg())
    vaga = E._gate(1)
    assert vaga.acquire(blocking=False)

    async def main():
        pedido = asyncio.ensure_future(eng.invoke("p", task="compress"))
        while E.queue_stats()["waiting"] != 1:      # o pedido chegou a fila
            await asyncio.sleep(0.01)
        pedido.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pedido
        vaga.release()                              # so agora a vaga abre
        # ao sair, o asyncio.run junta a thread do executor que esperava a vaga

    asyncio.run(main())
    assert E.queue_stats() == {"waiting": 0, "running": 0}
    assert vaga.acquire(blocking=False), "a thread da espera cancelada ficou com a vaga"
    vaga.release()


def test_vaga_pega_no_instante_do_cancelamento_e_devolvida():
    """As duas ordens da corrida entre a thread que pega a vaga e a corrotina que desiste."""
    class Vaga:
        def __init__(self, ao_pegar=None):
            self.em_uso, self.ao_pegar = 0, ao_pegar

        def acquire(self, timeout=None):
            self.em_uso += 1
            if self.ao_pegar:
                self.ao_pegar()
            return True

        def release(self):
            self.em_uso -= 1

    # a corrotina desiste depois de a thread pegar e antes de ela marcar: a thread devolve
    espera = E._Espera()
    vaga = Vaga(ao_pegar=lambda: setattr(espera, "desistiu", True))
    assert E._esperar_vaga(vaga, 5, espera) is False
    assert vaga.em_uso == 0 and espera.pegou is False

    # a thread marcou que pegou: quem desiste depois ve a marca (e devolve, em `_queued`)
    espera, vaga = E._Espera(), Vaga()
    assert E._esperar_vaga(vaga, 5, espera) is True
    assert vaga.em_uso == 1 and espera.pegou is True

    # quem ja desistiu nem tenta
    espera, vaga = E._Espera(), Vaga()
    espera.desistiu = True
    assert E._esperar_vaga(vaga, 5, espera) is False and vaga.em_uso == 0


@pytest.mark.parametrize("valor, esperado", [(30, 30.0), ("45", 45.0), (0, 900.0), (-1, 900.0), ("x", 900.0), (None, 900.0)])
def test_prazo_da_fila_invalido_cai_no_padrao(valor, esperado):
    cfg = _cfg()
    cfg.llama_queue_wait_sec = valor
    assert E._prazo_da_fila(cfg) == esperado
