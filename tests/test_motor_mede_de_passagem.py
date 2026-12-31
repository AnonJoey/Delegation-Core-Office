"""Sem calibracao, o motor mede a velocidade do modelo local no primeiro pedido que serve de medida.

`calibrate()` so roda na partida do servidor e so com `budget_mode = "auto"`. Nos outros modos ninguem
media, `calibracao.ler()` devolvia 0.0 para sempre e o prazo de leitura de todo pedido era o teto de
3600 s. Era o caso do servidor em 22/12/2026 (`budget_mode` "normal", sem `calibracao.json`): um pedido
que ficou sem resposta segurou a digestao 54 minutos, ate o daemon ser reiniciado.

Os testes nao medem tempo de parede: o relogio do motor e trocado, e o servidor falso o adianta.
"""
from __future__ import annotations

import asyncio
import time as _time

import httpx
import pytest

from delegation_core import calibracao
from delegation_core import engine as E
from delegation_core.config import Config


class _Relogio:
    """O modulo `time` do motor, com o `monotonic` na mao do teste."""

    def __init__(self):
        self.agora = 1000.0

    def monotonic(self):
        return self.agora

    def __getattr__(self, nome):
        return getattr(_time, nome)


@pytest.fixture
def motor(monkeypatch):
    """Um motor com um servidor falso: `servidor.resposta` e o JSON devolvido, `servidor.leva_s` o tempo."""
    E._reset_queue_for_tests()
    relogio = _Relogio()
    monkeypatch.setattr(E, "time", relogio)

    class servidor:
        resposta = {"choices": [{"message": {"content": "ok"}}]}
        leva_s = 8.0
        prazos = []

    class _Resposta:
        status_code = 200

        def json(self):
            return servidor.resposta

    async def post(self, url, **kw):
        servidor.prazos.append(kw["timeout"].read)
        relogio.agora += servidor.leva_s
        return _Resposta()

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(E.DelegationEngine, "ensure_running", lambda self, force=False: asyncio.sleep(0, result=True))
    eng = E.DelegationEngine(Config(vault_path="/tmp", llama_binary="x", llama_model="y", engine_mode="local"))
    yield eng, servidor
    E._reset_queue_for_tests()


def _resposta(tokens: int, texto: str = "ok", **extra) -> dict:
    return {"choices": [{"message": {"content": texto}}], "usage": {"completion_tokens": tokens}, **extra}


def test_sem_calibracao_o_primeiro_pedido_que_serve_grava_a_velocidade(motor):
    eng, servidor = motor
    assert calibracao.ler() == 0.0
    servidor.resposta = _resposta(200)                       # 200 tokens em 8 s
    assert asyncio.run(eng.invoke("p" * 3000, task="digestao", max_tokens=500)) == "ok"
    assert calibracao.ler() == 25.0
    assert calibracao.ARQUIVO.is_file()


def test_o_prazo_de_leitura_do_pedido_seguinte_sai_do_teto(motor):
    eng, servidor = motor
    servidor.resposta = _resposta(200)
    asyncio.run(eng.invoke("p" * 3000, task="digestao", max_tokens=500))
    asyncio.run(eng.invoke("p" * 3000, task="digestao", max_tokens=500))
    antes, depois = servidor.prazos
    assert antes == E._PRAZO_TETO_S == 3600.0                # sem medida, o teto
    assert depois == E._prazo_de_leitura(25.0, 500, 3000) == 240.0


def test_a_velocidade_de_geracao_que_o_servidor_informa_vale_mais_que_a_conta(motor):
    eng, servidor = motor
    servidor.resposta = _resposta(300, timings={"predicted_n": 300, "predicted_per_second": 41.537})
    asyncio.run(eng.invoke("p", task="digestao"))
    assert calibracao.ler() == 41.54                         # e nao 300 / 8


@pytest.mark.parametrize("resposta", [
    _resposta(20),                                           # resposta curta mede o prompt, nao a geracao
    _resposta(63),
    {"choices": [{"message": {"content": "ok"}}]},           # servidor que nao informa o uso
    _resposta(20, timings={"predicted_n": 20, "predicted_per_second": 90.0}),
])
def test_resposta_curta_ou_sem_uso_nao_vira_medida(motor, resposta):
    eng, servidor = motor
    servidor.resposta = resposta
    assert asyncio.run(eng.invoke("p", task="classify")) == "ok"
    assert calibracao.ler() == 0.0 and not calibracao.ARQUIVO.exists()


def test_quem_ja_tem_calibracao_fica_com_ela(motor):
    eng, servidor = motor
    calibracao.gravar(30.0)
    servidor.resposta = _resposta(200)                       # mediria 25.0
    asyncio.run(eng.invoke("p", task="digestao"))
    assert calibracao.ler() == 30.0


def test_resposta_vazia_nao_e_medida(motor):
    eng, servidor = motor
    servidor.resposta = _resposta(4096, texto="")
    with pytest.raises(E.EmptyAnswer):
        asyncio.run(eng.invoke("p", task="digestao"))
    assert calibracao.ler() == 0.0


def test_falha_ao_medir_nao_derruba_o_pedido_respondido(motor, monkeypatch):
    eng, servidor = motor
    servidor.resposta = _resposta(200)

    def quebra(valor):
        raise OSError("disco cheio")

    monkeypatch.setattr(calibracao, "gravar", quebra)
    assert asyncio.run(eng.invoke("p", task="digestao")) == "ok"


@pytest.mark.parametrize("dados, decorrido, esperado", [
    ({"usage": {"completion_tokens": 64}}, 4.0, 16.0),
    ({"usage": {"completion_tokens": 640}}, 0.1, 1280.0),    # tempo abaixo do piso conta como o piso
    ({"usage": {"completion_tokens": 640}}, 0.0, 0.0),
    ({"usage": {"completion_tokens": "muitos"}}, 4.0, 0.0),
    ({"usage": None}, 4.0, 0.0),
    ({"timings": {"predicted_n": 100, "predicted_per_second": 0}, "usage": {"completion_tokens": 100}}, 4.0, 25.0),
    ({"timings": "?"}, 4.0, 0.0),
    (None, 4.0, 0.0),
])
def test_velocidade_do_pedido(dados, decorrido, esperado):
    assert E._velocidade_do_pedido(dados, decorrido) == esperado
